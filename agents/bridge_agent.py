"""
Bridge Agent - Multi-room voice anonymization via STT->TTS bridging

Each user gets their own private room (user:{user_id}) and their own bridge agent (agent:{user_id}).
The agent:
1. Connects to the user's home room (listen-only: can_subscribe=True, can_publish=False)
2. Subscribes to the user's microphone
3. Performs STT (Speech-to-Text) on the audio via a configurable STTProvider
4. Connects to remote users' rooms (speak-only: can_publish=True, can_subscribe=False)
5. Synthesizes speech via a configurable TTSProvider and publishes to remote rooms

This ensures:
- No room ever contains more than one human user
- Users never hear raw human audio
- Only synthetic audio crosses room boundaries
- Anonymity is enforced structurally
"""
import asyncio
import logging
import re
import threading
import os
import json
import time
import uuid
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, Set, Optional
import numpy as np
from livekit import rtc, api
import websockets
from utils.latency_tracer import tracer as latency_tracer, log_latency_report
from utils.text_utils import normalize_words
from agents.stt_provider import STTProvider
from agents.tts_provider import TTSProvider, TTSStreamingSession
from agents.stt.assemblyai_stt import AssemblyAISpeechRecognizer
from agents.tts.cartesia_tts import CartesiaSpeechSynthesizer

# Configure logging
logging.basicConfig(level=logging.INFO, format='%(levelname)s:%(name)s:%(message)s')
logger = logging.getLogger(__name__)

# Suppress noisy loggers
logging.getLogger('websockets').setLevel(logging.WARNING)
logging.getLogger('httpcore').setLevel(logging.WARNING)
logging.getLogger('httpx').setLevel(logging.WARNING)
logging.getLogger('assemblyai').setLevel(logging.DEBUG)
logging.getLogger('livekit').setLevel(logging.WARNING)
logging.getLogger('cartesia').setLevel(logging.WARNING)

# Track running agents per user with thread safety
running_agents: Dict[str, bool] = {}
agent_instances: Dict[str, 'BridgeAgent'] = {}  # Track agent instances for updates
_agents_lock = threading.Lock()


def is_livekit_cloud(url: str) -> bool:
    """
    Check if the LiveKit URL is a LiveKit Cloud URL.
    
    LiveKit Cloud URLs typically contain '.livekit.cloud' in the domain.
    
    Args:
        url: LiveKit server URL (e.g., 'wss://your-project.livekit.cloud' or 'ws://localhost:7880')
    
    Returns:
        True if the URL is a LiveKit Cloud URL, False otherwise
    """
    if not url:
        return False
    return '.livekit.cloud' in url.lower()


def _log_room_latency_report(line_id: str, user_id: str, stats: dict):
    """Pretty-print aggregate latency stats at the end of a room session."""
    if stats.get('count', 0) == 0:
        logger.info(f"📊 Room report [line:{line_id}] user={user_id}: no utterances recorded")
        return

    def fmt(metric):
        m = stats.get(metric)
        if not m:
            return 'n/a'
        return f"p50={m['p50']}ms  p95={m['p95']}ms  p99={m['p99']}ms  avg={m['avg']}ms"

    e2e = stats.get('e2e_server_ms', {})
    icon = ''
    if e2e:
        icon = "✅" if e2e['p95'] < 700 else ("⚠️" if e2e['p95'] < 1000 else "❌")

    lines = [
        f"📊 Room report [line:{line_id}] user={user_id} — {stats['count']} utterance(s):",
        f"   STT:        {fmt('stt_latency_ms')}",
        f"   TTS TTFB:   {fmt('tts_ttfb_ms')}",
        f"   E2E server: {fmt('e2e_server_ms')} {icon}",
    ]
    logger.info("\n".join(lines))


class BridgeAgent:
    """
    Bridge agent that connects user's private room to remote users' rooms.
    Performs STT in home room and TTS in remote rooms.
    """
    
    def __init__(self, user_id: str, livekit_url: str, api_key: str, api_secret: str,
                 assemblyai_key: str = None, cartesia_key: str = None, cartesia_voice: str = None,
                 streaming_mode: bool = True, line_id: str = None,
                 connection_state: str = 'preview', client_stt: bool = False,
                 rvc_mode: bool = False, rvc_service_url: str = None,
                 rvc_voice_name: str = "", rvc_pitch_shift: int = 0):
        self.user_id = user_id
        self.livekit_url = livekit_url
        self.api_key = api_key
        self.api_secret = api_secret
        self.streaming_mode = streaming_mode  # Streaming mode: start TTS on partial transcripts (lower latency)
        self.line_id = line_id  # Line ID for group communication
        self.connection_state = connection_state  # preview (with echo) or connected (bridging to line room)
        self.client_stt = client_stt  # If True, use client-side STT instead of server-side

        # Provider instances (set below based on mode / API keys)
        self.stt: Optional[STTProvider] = None
        self.tts: Optional[TTSProvider] = None

        # RVC mode: skip STT/TTS, convert voice directly via rvc_python
        self.rvc_mode = rvc_mode
        self._rvc_pipeline: Optional['RVCVoicePipeline'] = None
        self._rvc_executor: Optional[ThreadPoolExecutor] = None

        if rvc_mode:
            if not rvc_service_url:
                raise ValueError("rvc_service_url is required when rvc_mode=True")
            from agents.rvc_pipeline import RVCVoicePipeline
            self._rvc_pipeline = RVCVoicePipeline(
                http_url=rvc_service_url,
                voice_name=rvc_voice_name,
                pitch_shift=rvc_pitch_shift,
            )
            self._rvc_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="rvc")
            # stt and tts stay None (already initialised above) in RVC mode

        # Determine if using LiveKit Cloud participant forwarding
        self.use_participant_forwarding = is_livekit_cloud(livekit_url)
        
        # Agent identities - different per room to avoid conflicts
        self.home_agent_identity = f"agent:{user_id}:home"
        self.line_agent_identity = f"agent:{user_id}:line"
        
        # Home room (where the user is)
        self.home_room_name = f"user:{user_id}"
        self.home_room: Optional[rtc.Room] = None
        self.home_source: Optional[rtc.AudioSource] = None  # For preview mode (echo)
        self.home_track: Optional[rtc.LocalAudioTrack] = None  # For preview mode (echo)
        self.user_participant: Optional[rtc.RemoteParticipant] = None  # Track user participant
        self.user_audio_publication: Optional[rtc.RemoteTrackPublication] = None  # Track user audio publication
        self._audio_processing_task: Optional[asyncio.Task] = None  # Track active audio processing loop
        self.agent_is_speaking = False  # Track when agent is broadcasting to prevent echo
        self.last_broadcast_end_time = 0  # Track when last broadcast ended for echo suppression
        self.echo_suppression_duration = float(os.environ.get('ECHO_SUPPRESSION_DURATION', '1.0'))  # Seconds to ignore audio after broadcast ends
        
        # Line room (where agents publish synthetic audio for all users in line)
        self.line_room_name = f"line:{line_id}" if line_id else None
        self.line_room: Optional[rtc.Room] = None
        self.line_source: Optional[rtc.AudioSource] = None
        self.line_track: Optional[rtc.LocalAudioTrack] = None
        
        # STT/TTS - Initialize with real services if API keys are provided (skipped in RVC mode)
        if not rvc_mode:
            if client_stt:
                # Client-side STT mode - skip server-side STT initialization
                self.stt = None
                logger.info(f"Agent {user_id}: Client-side STT mode - skipping server STT")
            elif assemblyai_key:
                try:
                    self.stt = AssemblyAISpeechRecognizer(assemblyai_key, sample_rate=16000)
                    logger.info(f"Agent {user_id}: Using AssemblyAI for STT")
                except Exception as e:
                    logger.error(f"Failed to initialize AssemblyAI: {e}")
                    raise
            else:
                logger.warning(f"Agent {user_id}: No AssemblyAI API key provided")
                raise ValueError("AssemblyAI API key is required when not using client STT")

            if cartesia_key:
                try:
                    voice_id = cartesia_voice or "a0e99841-438c-4a64-b679-ae501e7d6091"
                    self.tts = CartesiaSpeechSynthesizer(cartesia_key, voice_id=voice_id, sample_rate=48000)
                    logger.info(f"Agent {user_id}: Using Cartesia {self.tts.model_id} for TTS")
                except Exception as e:
                    logger.error(f"Failed to initialize Cartesia: {e}")
                    raise
            else:
                logger.warning(f"Agent {user_id}: No Cartesia API key provided")
                raise ValueError("Cartesia API key is required")
        
        # Broadcast queue — all transcripts (from server STT or client STT) are
        # enqueued here and processed sequentially so broadcasts never overlap.
        self._broadcast_queue: Optional[asyncio.Queue] = None
        self._broadcast_drain_task: Optional[asyncio.Task] = None

        # Last text broadcast via client STT path (for dedup + queue replacement)
        self._client_last_broadcast: str = ""

        # User speaking indicator — set when any transcript is received,
        # cleared after 2s of silence. Communicated via participant metadata.
        self._user_speaking = False
        self._speaking_timeout_task: Optional[asyncio.Task] = None
        self._speaking_timeout_seconds = 2.0

        # Active streaming TTS session (one at a time per user)
        self._streaming_session: Optional[TTSStreamingSession] = None

        # State
        self.running = False
        self.loop = None
    
    async def start(self, line_id: str = None):
        """
        Start the bridge agent.
        
        Args:
            line_id: Line ID for group communication (optional for backward compatibility)
        """
        if not self.api_key or not self.api_secret:
            logger.warning(f"LiveKit credentials not configured, bridge agent for {self.user_id} will not start")
            return
        
        # Update line_id if provided (for dynamic updates)
        if line_id:
            self.line_id = line_id
            self.line_room_name = f"line:{line_id}"
        
        self.loop = asyncio.get_event_loop()
        self.running = True

        if not self.rvc_mode:
            self._broadcast_queue = asyncio.Queue()
            self._broadcast_drain_task = asyncio.ensure_future(self._broadcast_drain_loop())

        # Open persistent Cartesia WebSocket (avoids per-call HTTP overhead)
        if self.tts:
            await self.loop.run_in_executor(None, self.tts.start)

        # Load RVC model (warm-up included — deferred to here to keep __init__ fast)
        if self._rvc_pipeline and self._rvc_executor:
            try:
                await self.loop.run_in_executor(self._rvc_executor, self._rvc_pipeline.load)
                logger.info(f"RVC model loaded for user {self.user_id}")
            except Exception as e:
                logger.error(f"RVC model load failed: {e} — disabling RVC pipeline")
                self._rvc_pipeline = None  # degrade gracefully to silence

        try:
            logger.info(f"🌉 Starting bridge agent for user: {self.user_id}")
            logger.info(f"   Home room: {self.home_room_name}")
            if self.line_room_name:
                logger.info(f"   Line room: {self.line_room_name}")
            else:
                logger.info(f"   No line room (user not in a line)")
            if self.client_stt:
                logger.info(f"   STT mode: Client-side (Web Speech API)")
            else:
                stt_name = type(self.stt).__name__ if self.stt else "None"
                logger.info(f"   STT mode: Server-side ({stt_name})")

            # Step 1: Connect to home room (listen only or with echo)
            await self._connect_to_home_room()
            
            # Step 2: Connect to line room (speak only) only if in connected state and in a line
            # In preview state, we stay in echo mode only
            if self.connection_state == 'connected' and self.line_room_name:
                logger.info(f"   Connection state: connected - bridging to line room")
                await self._connect_to_line_room()
            else:
                logger.info(f"   Connection state: {self.connection_state} - staying in preview (echo only)")
            
            # Step 3: Keep running
            logger.info(f"✅ Bridge agent for user {self.user_id} is fully connected")
            while self.running:
                await asyncio.sleep(1)
                
        except Exception as e:
            logger.error(f"❌ Error in bridge agent for user {self.user_id}: {e}", exc_info=True)
        finally:
            try:
                await asyncio.wait_for(self.stop(), timeout=10.0)
            except asyncio.TimeoutError:
                logger.warning(f"⚠️  stop() timed out for user {self.user_id}, forcing exit")
    
    async def _connect_to_home_room(self):
        """Connect to home room with listen-only permissions (or publish if in preview state or using participant forwarding)"""
        logger.info(f"📥 Connecting to home room: {self.home_room_name}")
        
        # Determine if we should allow publishing in home room
        # Allow publish if: 
        # 1. In preview state (for echo), OR
        # 2. In connected state AND using LiveKit Cloud (for participant forwarding)
        can_publish = (
            self.connection_state == 'preview' or 
            (self.connection_state == 'connected' and self.use_participant_forwarding)
        )
        
        # Build grants - add room_admin and destination_room for LiveKit Cloud forwarding
        grants_kwargs = {
            'room_join': True,
            'room': self.home_room_name,
            'can_publish': can_publish,
            'can_subscribe': True,   # Always can subscribe in home room
            'can_publish_data': True,  # Needed to receive data channel messages
            'can_update_own_metadata': True  # Needed to set speaking attribute
        }
        
        # Add room_admin and destination_room grants for LiveKit Cloud forwarding
        # Only add these when agent can publish (needed for forwarding)
        if self.use_participant_forwarding and self.line_room_name and can_publish:
            grants_kwargs['room_admin'] = True
            grants_kwargs['destination_room'] = self.line_room_name
            logger.debug(f"   Adding room_admin and destination_room grants for forwarding to {self.line_room_name}")
        
        token = api.AccessToken(self.api_key, self.api_secret) \
            .with_identity(self.home_agent_identity) \
            .with_name(f"Bridge Agent for {self.user_id}") \
            .with_grants(api.VideoGrants(**grants_kwargs)) \
            .with_metadata('{"role": "bridge_agent", "type": "home"}')
        
        # Create and connect to room
        self.home_room = rtc.Room()
        self.home_room.on("track_subscribed", self._on_home_track_subscribed)
        self.home_room.on("participant_disconnected", self._on_home_participant_disconnected)

        # Register data channel listener for client-side STT transcripts
        if self.client_stt:
            self.home_room.on("data_received", self._on_data_received)
            logger.info(f"📡 Registered data_received handler for client STT")

        await self.home_room.connect(self.livekit_url, token.to_jwt())
        
        # Enable echo if in preview state
        if self.connection_state == 'preview':
            logger.info(f"✅ Connected to home room: {self.home_room_name} (PREVIEW STATE - Echo enabled)")
            if self.client_stt:
                logger.info(f"📡 Client STT mode active - waiting for transcripts via data channel")
            # In preview, create audio source to publish synthetic audio back to user
            _out_sr = self.tts.sample_rate if self.tts else 48000
            self.home_source = rtc.AudioSource(_out_sr, 1)
            self.home_track = rtc.LocalAudioTrack.create_audio_track(
                f"echo_{self.user_id}",
                self.home_source
            )
            await self.home_room.local_participant.publish_track(
                self.home_track,
                rtc.TrackPublishOptions()
            )
            logger.info(f"🔊 Echo track published in home room")
        elif self.connection_state == 'connected' and self.use_participant_forwarding:
            logger.info(f"✅ Connected to home room: {self.home_room_name} (LiveKit Cloud - preparing for participant forwarding)")
            # When using participant forwarding, we publish in home room and forward to line room
            _out_sr = self.tts.sample_rate if self.tts else 48000
            self.home_source = rtc.AudioSource(_out_sr, 1)
            self.home_track = rtc.LocalAudioTrack.create_audio_track(
                f"synthetic_{self.user_id}",
                self.home_source
            )
            await self.home_room.local_participant.publish_track(
                self.home_track,
                rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE)
            )
            logger.info(f"🔊 Synthetic track published in home room for forwarding")
        else:
            logger.info(f"✅ Connected to home room: {self.home_room_name}")
    
    async def _connect_to_line_room(self):
        """
        Connect to line room with speak-only permissions.
        
        If using LiveKit Cloud, uses ForwardParticipant API to forward the agent 
        from home room to line room. Otherwise, uses the traditional bridge agent 
        approach of creating a separate connection.
        """
        if not self.line_room_name:
            logger.warning(f"No line room name set for agent for user {self.user_id}")
            return
        
        # Check if already connected
        if self.line_room and self.line_source:
            logger.info(f"Already connected to line room: {self.line_room_name}")
            return
        
        if self.use_participant_forwarding:
            logger.info(f"📤 Using LiveKit Cloud ForwardParticipant API")
            await self._forward_participant_to_line_room()
        else:
            logger.info(f"📤 Using bridge agent connection (non-LiveKit Cloud)")
            await self._bridge_agent_connect_to_line_room()
    
    async def _forward_participant_to_line_room(self):
        """
        Forward the agent participant from home room to line room using LiveKit Cloud's 
        ForwardParticipant API. This is more efficient than creating a separate connection.
        
        Note: The agent must already be publishing a track in the home room before calling this.
        """
        try:
            logger.info(f"📤 Forwarding participant to line room: {self.line_room_name}")
            logger.debug(f"   Home room: {self.home_room_name}")
            logger.debug(f"   Home agent identity: {self.home_agent_identity}")
            logger.debug(f"   Destination line room: {self.line_room_name}")
            
            # Ensure we have a home_source (should be created in _connect_to_home_room)
            if not self.home_source:
                raise RuntimeError(
                    "Cannot forward participant: home_source not initialized. "
                    "The agent must be publishing a track in the home room before calling this method. "
                    "This typically happens when the agent is in 'connected' state but the home room "
                    "track was not properly set up. Check that _connect_to_home_room() was called first."
                )
            
            # Create LiveKit API client
            lkapi = api.LiveKitAPI(
                url=self.livekit_url,
                api_key=self.api_key,
                api_secret=self.api_secret
            )
            
            try:
                # Forward the agent participant from home room to line room
                await lkapi.room.forward_participant(
                    api.ForwardParticipantRequest(
                        room=self.home_room_name,
                        identity=self.home_agent_identity,
                        destination_room=self.line_room_name
                    )
                )
                
                logger.info(f"✅ Participant forwarded to line room: {self.line_room_name}")
                logger.info(f"   Agent tracks from home room will be published to line room")
                
                # Set line_source to home_source since we're forwarding tracks
                # The home room's audio source will be used for both rooms
                self.line_source = self.home_source
                
                # Note: We don't create a separate line_room connection or line_track
                # because the forwarding happens at the LiveKit server level
                
            finally:
                await lkapi.aclose()
                
        except Exception as e:
            logger.error(f"❌ Failed to forward participant to line room: {e}", exc_info=True)
            raise
    
    async def _bridge_agent_connect_to_line_room(self):
        """
        Connect to line room using traditional bridge agent approach.
        Creates a separate connection to the line room for non-LiveKit Cloud deployments.
        """
        try:
            logger.info(f"📤 Connecting to line room: {self.line_room_name}")
            logger.debug(f"   Home agent identity: {self.home_agent_identity}")
            logger.debug(f"   Line agent identity: {self.line_agent_identity}")
            logger.debug(f"   LiveKit URL: {self.livekit_url}")
            
            # Generate token with speak-only permissions (use line-specific identity)
            token = api.AccessToken(self.api_key, self.api_secret) \
                .with_identity(self.line_agent_identity) \
                .with_name(f"Bridge from {self.user_id}") \
                .with_grants(api.VideoGrants(
                    room_join=True,
                    room=self.line_room_name,
                    can_publish=True,
                    can_subscribe=True,  # Changed to True - maybe LiveKit requires this
                    can_update_own_metadata=True  # Needed to set speaking attribute
                )) \
                .with_metadata('{"role": "bridge_agent", "type": "line"}')
            
            logger.debug(f"Generated token for line room (pub: True, sub: True)")
            
            # Create and connect to room with timeout
            self.line_room = rtc.Room()
            logger.debug(f"Connecting to line room with 30s timeout...")
            
            try:
                await asyncio.wait_for(
                    self.line_room.connect(self.livekit_url, token.to_jwt()),
                    timeout=30.0
                )
            except asyncio.TimeoutError:
                logger.error(f"❌ Line room connection timed out after 30s")
                logger.error(f"   This usually indicates network/firewall issues or LiveKit server problems")
                logger.error(f"   Check that your LiveKit server is accessible and WebRTC ports are open")
                raise
            
            logger.info(f"✅ Line room connected: {self.line_room_name}")
            
            # Create audio source and track for publishing
            self.line_source = rtc.AudioSource(48000, 1)  # 48kHz, mono
            logger.debug(f"Created line audio source")
            
            self.line_track = rtc.LocalAudioTrack.create_audio_track(
                f"synthetic_{self.user_id}",
                self.line_source
            )
            logger.debug(f"Created line audio track")
            
            # Publish the track
            await self.line_room.local_participant.publish_track(
                self.line_track,
                rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE)
            )
            
            logger.info(f"✅ Connected to line room: {self.line_room_name}, published synthetic track")
            logger.info(f"   Line source created: {self.line_source is not None}, Line room active: {self.line_room is not None}")
        except Exception as e:
            logger.error(f"❌ Failed to connect to line room: {e}", exc_info=True)
            # Disconnect and clear line room variables on failure
            if self.line_room:
                try:
                    await self.line_room.disconnect()
                    logger.debug("Disconnected failed line room connection")
                except:
                    pass
            self.line_room = None
            self.line_source = None
            self.line_track = None
            raise
    
    def _on_home_participant_disconnected(
        self,
        participant: rtc.RemoteParticipant,
    ):
        """Handle user disconnecting from home room - stop the agent after a grace period"""
        if not participant.identity.startswith("agent:"):
            logger.info(f"User {participant.identity} disconnected from home room, will stop agent after grace period")
            self.loop.create_task(self._handle_user_disconnect(participant.identity))

    async def _handle_user_disconnect(self, identity: str):
        """Wait briefly then stop the agent, unless the user reconnected"""
        await asyncio.sleep(5)
        # Check if the user has reconnected
        if self.home_room and any(
            p.identity == identity
            for p in self.home_room.remote_participants.values()
        ):
            logger.info(f"User {identity} reconnected, keeping agent alive")
            return
        logger.info(f"User {identity} did not reconnect, stopping agent")
        self.running = False

    def _on_data_received(self, data: rtc.DataPacket):
        """Handle messages from clients via LiveKit data channel.

        Supported message types:
          transcript    - Client-side STT transcript (requires client_stt=True)
          latency_report - Client reports when first audio frame was received
        """
        participant_id = data.participant.identity if data.participant else 'unknown'
        logger.info(f"📨 Data received from {participant_id}: {len(data.data)} bytes")
        try:
            raw_data = data.data.decode('utf-8')
            logger.info(f"   Raw data: {raw_data[:200]}")
            payload = json.loads(raw_data)
            msg_type = payload.get('type')
            logger.info(f"   Parsed payload type: {msg_type}")

            if msg_type == 'transcript':
                if not self.client_stt:
                    logger.info(f"   Ignoring transcript - client_stt is disabled")
                    return
                text = payload.get('text', '').strip()
                is_final = payload.get('isFinal', True)
                logger.info(f"💬 Client STT transcript (final={is_final}): {text}")
                if text:
                    self._mark_user_speaking()
                if not text:
                    return

                stt_done_at = time.time()
                speech_start_at = payload.get('speechStartAt') or stt_done_at
                new_words = normalize_words(text)
                last_words = normalize_words(self._client_last_broadcast)

                if is_final:
                    if last_words and new_words[:len(last_words)] == last_words:
                        # Final extends what was already broadcast — same dedup logic
                        # as server STT: try queue upgrade, fall back to suffix.
                        remaining = new_words[len(last_words):]
                        if not remaining:
                            logger.debug(f"Skipping duplicate client final: {text!r}")
                        else:
                            replaced = self._try_replace_queued(
                                self._client_last_broadcast, text,
                                stt_done_at=stt_done_at, speech_start_at=speech_start_at,
                            )
                            if replaced:
                                logger.info(f"💬 Client STT (queue upgraded to final): {text}")
                            else:
                                orig_words = text.split()
                                suffix = " ".join(orig_words[len(last_words):]).strip()
                                if suffix:
                                    logger.info(f"💬 Client STT (suffix): {suffix}")
                                    self._enqueue_broadcast(suffix, stt_done_at,
                                                            utterance_id=str(uuid.uuid4()),
                                                            speech_start_at=speech_start_at)
                        self._client_last_broadcast = text
                    else:
                        utterance_id = str(uuid.uuid4())
                        logger.info(f"   Enqueuing client final (utterance: {utterance_id[:8]}...)")
                        self._enqueue_broadcast(text, stt_done_at,
                                                utterance_id=utterance_id,
                                                speech_start_at=speech_start_at)
                        self._client_last_broadcast = text
                else:
                    # Partial — if it extends the last queued item, upgrade it in-place
                    # before TTS starts. This prevents echoing mid-sentence fragments.
                    if last_words and new_words[:len(last_words)] == last_words and len(new_words) > len(last_words):
                        replaced = self._try_replace_queued(
                            self._client_last_broadcast, text,
                            stt_done_at=stt_done_at, speech_start_at=speech_start_at,
                        )
                        if replaced:
                            logger.debug(f"💬 Client STT (queue upgraded with partial): {text}")
                            self._client_last_broadcast = text

            elif msg_type == 'latency_report':
                # Client reports when it received the first audio frame for an utterance.
                # audio_received_at should be a Unix timestamp (seconds) from the client.
                utterance_id = payload.get('utterance_id')
                audio_received_at = payload.get('audio_received_at')
                if utterance_id and audio_received_at:
                    latency_tracer.mark(utterance_id, 'audio_received_client', float(audio_received_at))
                    logger.info(f"📡 Client latency report for utterance {utterance_id[:8]}: "
                                f"audio_received_at={audio_received_at}")

        except Exception as e:
            logger.error(f"Error processing client data message: {e}", exc_info=True)

    def _on_home_track_subscribed(
        self,
        track: rtc.Track,
        publication: rtc.RemoteTrackPublication,
        participant: rtc.RemoteParticipant,
    ):
        """Handle track subscription in home room - start processing audio"""
        logger.info(f"🎤 Subscribed to track in home room: {track.sid} from {participant.identity}")
        
        # Only process audio tracks from the user (not from other agents)
        if track.kind == rtc.TrackKind.KIND_AUDIO and not participant.identity.startswith("agent:"):
            # Cancel any existing audio processing loop to prevent duplicates
            # (e.g. user reconnects after participant forwarding causes a brief disconnect)
            if self._audio_processing_task and not self._audio_processing_task.done():
                logger.info(f"⚠️  Cancelling previous audio processing loop (new track from {participant.identity})")
                self._audio_processing_task.cancel()

            # Track user participant and publication for muting in echo mode
            # Note: By design, only one user should be in their home room at a time
            self.user_participant = participant
            self.user_audio_publication = publication
            if self.rvc_mode:
                logger.info(f"✅ Starting RVC voice conversion loop for {participant.identity}")
                self._audio_processing_task = self.loop.create_task(
                    self._rvc_audio_loop(track, participant))
            else:
                logger.info(f"✅ Starting STT->TTS bridge for {participant.identity}")
                self._audio_processing_task = self.loop.create_task(
                    self._process_home_audio(track, participant))
    
    async def _process_home_audio(self, track: rtc.AudioTrack, participant: rtc.RemoteParticipant):
        """
        Process audio from home room:
        1. Read PCM frames
        2. Run STT to get text (if server-side STT)
        3. Run TTS to generate synthetic audio
        4. Publish to all remote rooms

        Now supports streaming: starts TTS for partial transcripts without waiting for complete utterances.
        When client_stt is enabled, STT is handled by the browser and this method only processes
        audio for LiveKit purposes (the actual transcription comes via data channel).
        """
        logger.info(f"🔄 Starting audio processing pipeline for {participant.identity}")

        # If using client-side STT, we don't process audio for STT
        # The client sends transcripts via data channel which are handled by _on_data_received
        if self.client_stt:
            logger.info(f"🎤 Client STT mode - audio processing skipped (transcripts via data channel)")
            # Just keep the audio stream alive but don't process it
            try:
                audio_stream = rtc.AudioStream(track)
                async for _ in audio_stream:
                    pass  # Audio flows to LiveKit but we don't process it
            except asyncio.CancelledError:
                logger.info(f"🛑 Audio stream cancelled for {participant.identity}")
            except Exception as e:
                logger.error(f"❌ Error in client STT audio stream: {e}")
            return

        # Lazy-start the STT session now that a user track has appeared.
        # This avoids opening a wasted session for users who never speak.
        if self.stt and not self.stt.is_connected:
            await self.stt.start()

        # Track what we've already processed to avoid duplicates
        last_broadcast = ""  # Last text we actually broadcast
        last_partial = ""  # Last partial we saw

        try:
            audio_stream = rtc.AudioStream(track)
            frame_count = 0

            logger.info(f"📻 Audio stream created, waiting for frames...")

            async for event in audio_stream:
                audio_frame = event.frame
                frame_count += 1

                # Skip processing if agent is currently speaking (prevents echo in preview mode)
                if self.agent_is_speaking:
                    continue

                # Skip processing if we're in echo suppression period after broadcast (preview mode only)
                # Only call time.time() when in preview mode and suppression window is active
                if self.connection_state == 'preview' and self.last_broadcast_end_time > 0:
                    now = time.time()
                    if now - self.last_broadcast_end_time < self.echo_suppression_duration:
                        continue
                
                # Run STT on the frame (non-blocking — just feeds audio and checks queue)
                transcript_data = await self.stt.recognize(audio_frame)

                if transcript_data:
                    text = transcript_data.get('text', '')
                    is_final = transcript_data.get('is_final', False)
                    stt_done_at = transcript_data.get('stt_done_at')
                    utterance_id = transcript_data.get('utterance_id')
                    speech_start_at = transcript_data.get('speech_start_at')
                    # full_text is set on diff broadcasts — the complete accumulated text
                    # up to this point, used for dedup even though only the diff was sent.
                    full_text = transcript_data.get('full_text', text)

                    if text:
                        self._mark_user_speaking()

                    if is_final:
                        if self._streaming_session is not None:
                            # Finalize the in-progress streaming session
                            session = self._streaming_session
                            self._streaming_session = None
                            logger.info(f"💬 User {self.user_id} said (FINAL streaming): {text}")
                            if self.connection_state == 'preview':
                                await self._mute_user_microphone()
                            finalized = await session.finalize(text, stt_done_at=stt_done_at)
                            if self.connection_state == 'preview':
                                await self._unmute_user_microphone()
                            await self._set_speaking_attribute(False)
                            if not finalized:
                                # Conflict — session audio is already playing; fall back to queue
                                await session.cancel()
                                self._enqueue_broadcast(text, stt_done_at,
                                                        utterance_id=utterance_id,
                                                        speech_start_at=speech_start_at)
                            last_broadcast = text
                            last_partial = ""
                        else:
                            # No streaming session — existing dedup + queue logic
                            new_words = normalize_words(text)
                            last_words = normalize_words(last_broadcast)
                            # If the new text starts with the same words as last broadcast,
                            # the timeout already sent this content — avoid full re-broadcast.
                            if last_words and new_words[:len(last_words)] == last_words:
                                remaining = new_words[len(last_words):]
                                if not remaining:
                                    logger.debug(f"Skipping duplicate final (covered by last broadcast): {text[:60]!r}")
                                else:
                                    # The natural final extends the timeout partial.
                                    # Best case: TTS hasn't started yet — upgrade the queued
                                    # item to the full text so the user hears a complete sentence.
                                    # Fallback: TTS is already in progress — enqueue just the
                                    # suffix so the user still hears the missing words.
                                    replaced = self._try_replace_queued(
                                        last_broadcast, text,
                                        stt_done_at=stt_done_at,
                                        utterance_id=utterance_id,
                                        speech_start_at=speech_start_at,
                                    )
                                    if replaced:
                                        logger.info(f"💬 User {self.user_id} said (FINAL, queue upgraded): {text}")
                                    else:
                                        orig_words = text.split()
                                        suffix = " ".join(orig_words[len(last_words):]).strip()
                                        if suffix:
                                            logger.info(f"💬 User {self.user_id} said (FINAL suffix): {suffix}")
                                            self._enqueue_broadcast(suffix, stt_done_at,
                                                                    utterance_id=utterance_id,
                                                                    speech_start_at=speech_start_at)
                                last_broadcast = text
                            elif text and text != last_broadcast:
                                logger.info(f"💬 User {self.user_id} said (FINAL): {text}")
                                self._enqueue_broadcast(text, stt_done_at,
                                                        utterance_id=utterance_id,
                                                        speech_start_at=speech_start_at)
                                # Use full_text so subsequent finals can match the full context,
                                # not just the diff fragment (e.g. "could" → full sentence).
                                last_broadcast = full_text
                            else:
                                logger.debug(f"Skipping duplicate final transcript: {text[:50]!r}")
                            last_partial = ""  # Reset partial tracker
                    elif not is_final and text and self.streaming_mode:
                        # Partial transcript — feed into streaming TTS session if provider supports it
                        self._mark_user_speaking()
                        if self.tts and self.tts.supports_streaming and len(normalize_words(text)) >= 4:
                            destinations = self._get_streaming_destinations()
                            if destinations:
                                if self._streaming_session is None:
                                    session = self.tts.create_streaming_session(
                                        destinations, self.loop,
                                        user_id=self.user_id, line_id=self.line_id,
                                    )
                                    if session:
                                        await session.start()
                                        self._streaming_session = session
                                        await self._set_speaking_attribute(True)
                                if self._streaming_session is not None:
                                    pushed = await self._streaming_session.push(
                                        text, utterance_id=utterance_id,
                                        speech_start_at=speech_start_at)
                                    if not pushed:
                                        # Conflict — new partial doesn't extend prior text
                                        await self._streaming_session.cancel()
                                        self._streaming_session = None
                    # else: non-streaming mode, ignore partials and wait for final

                # Log initial startup
                if frame_count == 1:
                    logger.info(f"✅ Started processing audio from {participant.identity}")

        except asyncio.CancelledError:
            if self._streaming_session is not None:
                await self._streaming_session.cancel()
                self._streaming_session = None
            logger.info(f"🛑 Audio processing loop cancelled for {participant.identity}")
        except Exception as e:
            logger.error(f"❌ Error processing home audio: {e}", exc_info=True)

    async def _rvc_audio_loop(self, track: rtc.AudioTrack, participant: rtc.RemoteParticipant):
        """
        Streaming RVC voice conversion loop (sliding-window, session-based).

        Every incoming audio frame is fed continuously to the server-side session.
        The client buffers chunk_ms (300ms) locally before each HTTP POST; the
        server accumulates a 1200ms window and returns 300ms of converted audio
        per call, keeping 900ms of overlap.

        Latency: ~1200ms initial warm-up (window filling), then ≤ 300–400ms
        per subsequent chunk (300ms accumulation + inference + upsample).
        No silence detection, no utterance boundaries — fully continuous.
        """
        from scipy.signal import resample_poly

        INPUT_SR              = 48000
        DOWNSAMPLE_FACTOR     = 3       # 48kHz → 16kHz
        OUT_SAMPLES_PER_FRAME = 960     # 20ms at 48kHz
        SILENCE_BYTES         = bytes(OUT_SAMPLES_PER_FRAME * 2)
        VAD_THRESHOLD         = float(os.environ.get('RVC_VAD_THRESHOLD', '0.005'))

        # How many 16kHz samples to accumulate before each POST.
        # Must equal the server's hop_ms (300ms = 4800 samples).
        CHUNK_SAMPLES = self._rvc_pipeline.chunk_samples

        output_q: asyncio.Queue = asyncio.Queue()

        # ── Emitter: wall-clock-anchored 50Hz, silence-fill when queue empty ──
        async def _emitter():
            frames_emitted = 0
            next_tick = time.monotonic()
            while True:
                try:
                    try:
                        frame_bytes = output_q.get_nowait()
                    except asyncio.QueueEmpty:
                        frame_bytes = SILENCE_BYTES
                    frame = rtc.AudioFrame(
                        data=frame_bytes,
                        sample_rate=INPUT_SR,
                        num_channels=1,
                        samples_per_channel=OUT_SAMPLES_PER_FRAME,
                    )
                    dests = self._get_streaming_destinations()
                    for source, _ in dests:
                        await source.capture_frame(frame)
                    frames_emitted += 1
                    if frames_emitted == 1:
                        logger.info(f"RVC emitter: first frame to {len(dests)} dest(s)")
                    next_tick += 0.02
                    await asyncio.sleep(max(0.0, next_tick - time.monotonic()))
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    logger.error(f"RVC emitter error: {e}", exc_info=True)
                    next_tick = time.monotonic() + 0.02
                    await asyncio.sleep(0.02)

        def _upsample(result_16k: np.ndarray) -> np.ndarray:
            """CPU-bound: upsample 16kHz → 48kHz. Safe to run in executor."""
            return np.clip(
                resample_poly(result_16k.astype(np.float32), 3, 1),
                -32768, 32767,
            ).astype(np.int16)

        def _enqueue_frames(audio_48k: np.ndarray) -> None:
            for i in range(0, len(audio_48k), OUT_SAMPLES_PER_FRAME):
                frame_chunk = audio_48k[i : i + OUT_SAMPLES_PER_FRAME]
                if len(frame_chunk) < OUT_SAMPLES_PER_FRAME:
                    padded = np.zeros(OUT_SAMPLES_PER_FRAME, dtype=np.int16)
                    padded[:len(frame_chunk)] = frame_chunk
                    frame_chunk = padded
                output_q.put_nowait(frame_chunk.tobytes())

        # ── Chunk sender: serialises HTTP POSTs, handles output hops ─────────
        # Bounded queue prevents unbounded growth if inference stalls.
        chunk_q: asyncio.Queue = asyncio.Queue(maxsize=6)

        async def _chunk_sender():
            hops_received = 0
            while True:
                chunk = await chunk_q.get()
                if chunk is None:   # shutdown sentinel
                    break
                try:
                    # push() does local buffering + HTTP POST — blocking I/O,
                    # must run in thread so the event loop stays responsive.
                    result = await self.loop.run_in_executor(
                        self._rvc_executor, self._rvc_pipeline.push, chunk
                    )
                    if result is not None and len(result) > 0:
                        result_48k = await self.loop.run_in_executor(
                            None, _upsample, result
                        )
                        hops_received += 1
                        rms = float(np.sqrt(np.mean(result_48k.astype(np.float32) ** 2)))
                        logger.debug(
                            f"RVC hop #{hops_received}: "
                            f"out={len(result_48k)} samples rms={rms:.1f}"
                        )
                        _enqueue_frames(result_48k)
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    logger.error(f"RVC chunk sender error: {e}", exc_info=True)

        emitter_task = self.loop.create_task(_emitter())
        sender_task  = self.loop.create_task(_chunk_sender())

        local_buf = np.empty(0, dtype=np.int16)

        try:
            logger.info(
                f"✅ Started RVC streaming loop for {participant.identity} "
                f"(chunk={CHUNK_SAMPLES} samples / {CHUNK_SAMPLES/16:.0f}ms, "
                f"session={self._rvc_pipeline._session_id})"
            )

            audio_stream = rtc.AudioStream(track)
            async for event in audio_stream:
                if not (self._rvc_pipeline and self._rvc_executor):
                    continue

                audio_16k = np.frombuffer(event.frame.data, dtype=np.int16)[::DOWNSAMPLE_FACTOR]

                # Lightweight VAD for echo-suppression bookkeeping only —
                # audio is forwarded regardless (silence converts to silence).
                rms = np.sqrt(np.mean(audio_16k.astype(np.float32) ** 2)) / 32768.0
                if rms > VAD_THRESHOLD:
                    self._mark_user_speaking()

                local_buf = np.concatenate((local_buf, audio_16k))

                # Dispatch full chunks to the sender without blocking the loop.
                while len(local_buf) >= CHUNK_SAMPLES:
                    chunk = local_buf[:CHUNK_SAMPLES].copy()
                    local_buf = local_buf[CHUNK_SAMPLES:]
                    if chunk_q.full():
                        # Queue full = inference is falling behind. Drain all
                        # stale chunks so the sender processes the freshest audio
                        # after the current slow inference finishes, rather than
                        # digging through a backlog of old audio.
                        drained = 0
                        while not chunk_q.empty():
                            try:
                                chunk_q.get_nowait()
                                drained += 1
                            except asyncio.QueueEmpty:
                                break
                        logger.warning(
                            f"RVC: chunk queue full — drained {drained} stale chunk(s)"
                        )
                    chunk_q.put_nowait(chunk)

        except asyncio.CancelledError:
            if self._rvc_pipeline:
                self._rvc_pipeline.reset()
            logger.info(f"RVC streaming loop cancelled for {participant.identity}")
        except Exception as e:
            logger.error(f"❌ Error in RVC streaming loop: {e}", exc_info=True)
        finally:
            sender_task.cancel()
            emitter_task.cancel()
            await asyncio.gather(sender_task, emitter_task, return_exceptions=True)

    def _try_replace_queued(self, old_text: str, new_text: str,
                            stt_done_at: float = None, utterance_id: str = None,
                            speech_start_at: float = None) -> bool:
        """
        If the broadcast queue's last pending item matches old_text (by normalized words),
        replace it with new_text in-place. Returns True if replacement succeeded.

        This is called when a natural final extends a timeout-fired partial: if TTS hasn't
        started yet the queued partial can be upgraded to the full sentence, so the user
        hears a complete sentence with no extra queue wait.
        """
        if not self._broadcast_queue or self._broadcast_queue.empty():
            return False

        # Drain the queue — safe because we're on the asyncio event loop and the
        # drain loop is awaiting queue.get(), so it won't interleave here.
        pending = []
        while not self._broadcast_queue.empty():
            try:
                pending.append(self._broadcast_queue.get_nowait())
            except asyncio.QueueEmpty:
                break

        old_norm = normalize_words(old_text)
        replaced = False
        if pending and normalize_words(pending[-1]['text']) == old_norm:
            pending[-1] = {
                'text': new_text,
                'stt_done_at': stt_done_at or pending[-1].get('stt_done_at'),
                'utterance_id': utterance_id or pending[-1].get('utterance_id'),
                'speech_start_at': speech_start_at or pending[-1].get('speech_start_at'),
            }
            replaced = True

        for item in pending:
            self._broadcast_queue.put_nowait(item)
        return replaced

    def _enqueue_broadcast(self, text: str, stt_done_at: float = None,
                           utterance_id: str = None, speech_start_at: float = None):
        """
        Enqueue a transcript for sequential broadcast.
        Safe to call from any context (data channel callbacks, audio loop, etc.).
        """
        if not self._broadcast_queue:
            return
        # Don't send empty or punctuation-only text to TTS
        if not text or not any(c.isalpha() or c.isdigit() for c in text):
            logger.debug(f"Skipping empty/punctuation-only broadcast: {repr(text)}")
            return
        self._broadcast_queue.put_nowait({
            'text': text,
            'stt_done_at': stt_done_at,
            'utterance_id': utterance_id,
            'speech_start_at': speech_start_at,
        })
        logger.debug(f"Enqueued broadcast (queue size: {self._broadcast_queue.qsize()}): {text[:50]}...")

    def _mark_user_speaking(self):
        """
        Mark the user as speaking and reset the silence timeout.
        Called on every transcript (including partials) from either STT path.
        Updates participant metadata in the line room so other clients can react.
        """
        # Reset the silence timeout
        if self._speaking_timeout_task and not self._speaking_timeout_task.done():
            self._speaking_timeout_task.cancel()

        if self.loop:
            self._speaking_timeout_task = self.loop.create_task(self._speaking_timeout())

        if not self._user_speaking:
            self._user_speaking = True
            self._update_speaking_metadata()

    async def _speaking_timeout(self):
        """Clear the speaking state after 2s of silence."""
        await asyncio.sleep(self._speaking_timeout_seconds)
        if self._user_speaking:
            self._user_speaking = False
            self._update_speaking_metadata()

    def _update_speaking_metadata(self):
        """Update participant attributes to reflect the current user speaking state."""
        if self.connection_state != 'connected':
            return

        value = "true" if self._user_speaking else "false"

        try:
            if self.use_participant_forwarding:
                # Forwarded participant — update on home room, propagates to line room
                if self.home_room and self.home_room.local_participant:
                    self.loop.create_task(self.home_room.local_participant.set_attributes({"user_speaking": value}))
            else:
                # Direct connection — update on line room
                if self.line_room and self.line_room.local_participant:
                    self.loop.create_task(self.line_room.local_participant.set_attributes({"user_speaking": value}))
        except Exception as e:
            logger.error(f"Failed to update user_speaking attribute: {e}")

    def _get_streaming_destinations(self) -> list:
        """
        Return the (source, name) destinations for streaming TTS based on connection state.
        """
        if self.connection_state == 'preview':
            return [(self.home_source, "home (echo)")] if self.home_source else []
        else:
            return [(self.line_source, f"line:{self.line_id}")] if self.line_source else []

    async def _broadcast_drain_loop(self):
        """
        Process the broadcast queue sequentially — one TTS broadcast at a time.
        Runs as a long-lived task for the lifetime of the agent.
        """
        logger.info(f"📢 Broadcast drain loop started for user {self.user_id}")
        try:
            while self.running:
                item = await self._broadcast_queue.get()
                text = item['text']
                stt_done_at = item.get('stt_done_at')
                utterance_id = item.get('utterance_id')
                speech_start_at = item.get('speech_start_at')
                try:
                    await self._broadcast_to_remote_rooms(text, stt_done_at=stt_done_at,
                                                          utterance_id=utterance_id,
                                                          speech_start_at=speech_start_at)
                except Exception as e:
                    logger.error(f"❌ Error in queued broadcast: {e}", exc_info=True)
        except asyncio.CancelledError:
            logger.info(f"🛑 Broadcast drain loop cancelled for user {self.user_id}")

    async def _mute_user_microphone(self):
        """
        Mark that the agent is speaking to prevent processing user audio during broadcast.
        This prevents echo in preview mode.
        """
        # Only active in preview mode (when echo is enabled)
        if self.connection_state != 'preview':
            return
        
        self.agent_is_speaking = True
        logger.debug(f"🔇 Agent speaking - suppressing user audio processing")
    
    async def _unmute_user_microphone(self):
        """
        Mark that the agent has finished speaking, resume processing user audio.
        Also flush any buffered transcripts that may contain echo.
        """
        # Only active in preview mode (when echo is enabled)
        if self.connection_state != 'preview':
            return
        
        # Clear the transcript queue to discard any echo that was transcribed during broadcast
        # Safety check: ensure stt exists (agent may be shutting down)
        if self.stt:
            self.stt.drain()
        
        self.agent_is_speaking = False
        self.last_broadcast_end_time = time.time()  # Record when broadcast ended
        logger.debug(f"🔊 Agent finished speaking - echo suppression active for {self.echo_suppression_duration}s")
    
    async def _set_speaking_attribute(self, speaking: bool):
        """
        Set a 'speaking' attribute on the agent's participant(s) so clients can
        reactively detect when the agent is producing audio.
        """
        value = "true" if speaking else "false"
        try:
            # In preview mode or participant forwarding, the agent is in the home room
            if self.home_room and self.home_room.local_participant and (
                self.connection_state == 'preview' or self.use_participant_forwarding
            ):
                await self.home_room.local_participant.set_attributes({"speaking": value})

            # In connected mode with bridge agent, also set on line room participant
            if (self.connection_state == 'connected' and not self.use_participant_forwarding
                    and self.line_room and self.line_room.local_participant):
                await self.line_room.local_participant.set_attributes({"speaking": value})
        except Exception as e:
            logger.debug(f"Failed to set speaking attribute: {e}")

    async def _broadcast_to_remote_rooms(self, text: str, stt_done_at: float = None,
                                          utterance_id: str = None, speech_start_at: float = None):
        """
        Broadcast synthetic speech based on connection state:
        - preview: only to home room (echo)
        - connected: to line room only

        Args:
            text: Transcribed text to synthesize and broadcast
            stt_done_at: Timestamp when STT produced this transcript (for latency logging)
            utterance_id: Correlation ID for end-to-end latency tracing
            speech_start_at: Timestamp when speech was first detected
        """
        # Determine destinations based on state
        # In preview state, only echo back to user
        if self.connection_state == 'preview':
            has_line_destination = False
            has_echo_destination = self.home_source is not None  # Echo only if home_source exists
        else:
            # In connected state, broadcast to line room only
            has_line_destination = (self.line_room_name is not None) and (self.line_source is not None)
            has_echo_destination = False
        
        if not has_line_destination and not has_echo_destination:
            logger.warning(f"No destination available for broadcast (state: {self.connection_state}, line_room_name: {self.line_room_name}, line_source: {self.line_source is not None}, line_room: {self.line_room is not None})")
            return
        
        room_count = 0
        if has_line_destination:
            room_count += 1
        if has_echo_destination:
            room_count += 1
        
        logger.info(f"📢 Broadcasting to {room_count} room(s) (id: {id(text)}): {text[:50]}...")
        
        # In preview mode, mute user microphone before broadcasting to prevent reverb
        # We track whether we muted to ensure we unmute in the finally block
        did_mute = False
        if has_echo_destination:
            await self._mute_user_microphone()
            did_mute = True
        
        try:
            # Signal that the agent is about to speak
            await self._set_speaking_attribute(True)

            # Stream TTS chunks directly to audio sources as they arrive
            logger.info(f"🎵 Synthesizing audio for (id: {id(text)}): '{text}'")

            destinations = []
            if has_echo_destination:
                destinations.append((self.home_source, "home (echo)"))
            if has_line_destination:
                destinations.append((self.line_source, f"line:{self.line_id}"))

            await self._stream_tts_to_sources(text, destinations, stt_done_at=stt_done_at,
                                               utterance_id=utterance_id, speech_start_at=speech_start_at)
        finally:
            # Signal that the agent has finished speaking
            await self._set_speaking_attribute(False)

            # In preview mode, unmute user microphone after broadcasting completes
            # Only unmute if we actually muted earlier
            if did_mute:
                await self._unmute_user_microphone()

    async def _stream_tts_to_sources(self, text: str, destinations: list, stt_done_at: float = None,
                                      utterance_id: str = None, speech_start_at: float = None):
        """
        Stream TTS audio chunks directly to audio sources as they arrive from Cartesia.
        This avoids waiting for the full synthesis before sending audio.

        Args:
            text: Text to synthesize
            destinations: List of (source, name) tuples to send audio to
            stt_done_at: Timestamp when STT produced this transcript (for latency logging)
            utterance_id: Correlation ID for latency tracing
            speech_start_at: Timestamp when speech was first detected
        """
        tts_start = time.time()

        # Start a latency trace for this utterance broadcast
        if utterance_id:
            latency_tracer.start(utterance_id, user_id=self.user_id, line_id=self.line_id)
            if speech_start_at:
                latency_tracer.mark(utterance_id, 'speech_start', speech_start_at)
            if stt_done_at:
                latency_tracer.mark(utterance_id, 'stt_complete', stt_done_at)
            latency_tracer.mark(utterance_id, 'tts_start', tts_start)

        if stt_done_at:
            logger.info(f"⏱️  STT latency: {(tts_start - stt_done_at) * 1000:.0f}ms")

        samples_per_frame = int(self.tts.sample_rate * 0.02)  # 20ms frames
        buf_deque = deque()  # deque of np.ndarray chunks
        buf_len = 0  # total samples across all chunks
        total_samples = 0
        first_frame_sent = False

        # Run the synchronous TTS generator in a thread to avoid blocking the event loop
        loop = asyncio.get_event_loop()
        chunk_queue = asyncio.Queue()

        ws_timing: dict = {}

        async def produce_chunks():
            try:
                gen = self.tts.synthesize_stream(text, ws_timing)
                while True:
                    chunk = await loop.run_in_executor(None, lambda: next(gen, None))
                    if chunk is None:
                        break
                    await chunk_queue.put(chunk)
            finally:
                await chunk_queue.put(None)  # sentinel

        producer = asyncio.ensure_future(produce_chunks())

        while True:
            chunk = await chunk_queue.get()
            if chunk is None:
                break
            buf_deque.append(chunk)
            buf_len += len(chunk)

            # Send complete 20ms frames as they become available
            while buf_len >= samples_per_frame:
                # Collect exactly samples_per_frame from the front of the deque
                parts = []
                remaining = samples_per_frame
                while remaining > 0:
                    head = buf_deque[0]
                    if len(head) <= remaining:
                        parts.append(buf_deque.popleft())
                        remaining -= len(head)
                    else:
                        parts.append(head[:remaining])
                        buf_deque[0] = head[remaining:]
                        remaining = 0
                frame_data = np.concatenate(parts) if len(parts) > 1 else parts[0]
                buf_len -= samples_per_frame
                total_samples += samples_per_frame

                frame = rtc.AudioFrame(
                    data=frame_data.tobytes(),
                    sample_rate=self.tts.sample_rate,
                    num_channels=1,
                    samples_per_channel=len(frame_data)
                )

                for source, _ in destinations:
                    await source.capture_frame(frame)

                if not first_frame_sent:
                    first_frame_sent = True
                    tts_first_frame = time.time()
                    if 'ws_send_at' in ws_timing and 'ws_first_chunk_at' in ws_timing:
                        cartesia_ms = (ws_timing['ws_first_chunk_at'] - ws_timing['ws_send_at']) * 1000
                        logger.info(f"⏱️  Cartesia TTFB (send→first chunk): {cartesia_ms:.0f}ms")
                    logger.info(f"⏱️  TTS first audio (incl. overhead): {(tts_first_frame - tts_start) * 1000:.0f}ms")
                    if stt_done_at:
                        logger.info(f"⏱️  STT→first audio: {(tts_first_frame - stt_done_at) * 1000:.0f}ms")
                    if utterance_id:
                        latency_tracer.mark(utterance_id, 'tts_first_frame_sent', tts_first_frame)
                        # All events are captured — log the report immediately rather than
                        # waiting for the full TTS audio to finish streaming (could be seconds).
                        report = latency_tracer.complete(utterance_id)
                        if report:
                            log_latency_report(report)

        # Send any remaining samples
        if buf_len > 0:
            remaining_buf = np.concatenate(list(buf_deque))
            frame = rtc.AudioFrame(
                data=remaining_buf.tobytes(),
                sample_rate=self.tts.sample_rate,
                num_channels=1,
                samples_per_channel=len(remaining_buf)
            )
            for source, _ in destinations:
                await source.capture_frame(frame)
            total_samples += len(remaining_buf)

        await producer  # ensure producer is done

        tts_end = time.time()
        duration = total_samples / self.tts.sample_rate
        dest_names = ", ".join(name for _, name in destinations)
        logger.info(f"  ✅ Streamed {duration:.2f}s of audio to {dest_names}")
        logger.info(f"⏱️  TTS total: {(tts_end - tts_start) * 1000:.0f}ms")
        if stt_done_at:
            logger.info(f"⏱️  STT→broadcast done: {(tts_end - stt_done_at) * 1000:.0f}ms (end-to-end)")
    
    async def add_peer(self, peer_user_id: str):
        """[DEPRECATED] Add a new peer to bridge with
        
        This method is kept for backward compatibility but is not needed
        with the line room architecture.
        """
        logger.info(f"add_peer called for {peer_user_id} but not needed with line room architecture")
    
    async def remove_peer(self, peer_user_id: str):
        """[DEPRECATED] Remove a peer from bridging
        
        This method is kept for backward compatibility but is not needed
        with the line room architecture.
        """
        logger.info(f"remove_peer called for {peer_user_id} but not needed with line room architecture")
    
    async def transition_to_connected(self):
        """
        Transition from preview to connected state.
        This stops echo mode and connects to the line room so others can hear the user.
        """
        if self.connection_state == 'connected':
            logger.info(f"Agent for user {self.user_id} already in connected state")
            return
        
        logger.info(f"🔄 Transitioning agent for user {self.user_id} from preview to connected")
        
        # Update connection state
        self.connection_state = 'connected'
        
        if self.use_participant_forwarding:
            # When using participant forwarding, we keep the home_source/home_track
            # because we'll forward them to the line room
            logger.info(f"   Using LiveKit Cloud participant forwarding - keeping home track for forwarding")
            # The track is already published in home room, just need to forward it
        else:
            # Stop echo mode (which was enabled in preview)
            if self.home_source:
                # Unpublish echo track from home room
                if self.home_track and self.home_room and self.home_room.local_participant:
                    try:
                        # Get the publication for this track
                        for pub in self.home_room.local_participant.track_publications.values():
                            if pub.track == self.home_track:
                                await self.home_room.local_participant.unpublish_track(pub.sid)
                                logger.info(f"   🔇 Unpublished echo track from home room")
                                break
                    except Exception as e:
                        logger.error(f"   ❌ Error unpublishing echo track: {e}")
                
                # Clear echo resources
                self.home_source = None
                self.home_track = None
        
        # Connect to line room if not already connected
        # For participant forwarding: check if line_source is not set
        # For bridge agent: check if line_room is not set
        should_connect = (
            self.line_room_name and 
            ((self.use_participant_forwarding and not self.line_source) or
             (not self.use_participant_forwarding and not self.line_room))
        )
        
        if should_connect:
            logger.info(f"   📤 Connecting to line room: {self.line_room_name}")
            try:
                await self._connect_to_line_room()
                logger.info(f"✅ Transitioned to connected state - now bridging to line room")
            except Exception as e:
                logger.error(f"   ❌ Failed to connect to line room during transition: {e}", exc_info=True)
                # Ensure variables are cleared on failure
                self.line_room = None
                self.line_source = None
                self.line_track = None
        elif not self.line_room_name:
            logger.warning(f"   ⚠️  No line room to connect to")
        else:
            logger.info(f"   ℹ️  Already connected to line room (source: {self.line_source is not None})")
    
    async def stop(self):
        """Stop the bridge agent and disconnect from all rooms"""
        logger.info(f"🛑 Stopping bridge agent for user {self.user_id}")
        self.running = False

        # Cancel broadcast drain loop and speaking timeout
        if self._broadcast_drain_task and not self._broadcast_drain_task.done():
            self._broadcast_drain_task.cancel()
        if self._speaking_timeout_task and not self._speaking_timeout_task.done():
            self._speaking_timeout_task.cancel()

        # Stop TTS WebSocket connection
        if self.tts:
            self.tts.stop()

        # Stop STT transcriber (if using server-side STT)
        if self.stt:
            await self.stt.stop()

        # Stop RVC executor and reset pipeline buffers
        if self._rvc_executor:
            self._rvc_executor.shutdown(wait=False)
            self._rvc_executor = None
        if self._rvc_pipeline:
            self._rvc_pipeline.reset()
            self._rvc_pipeline = None

        # Remove forwarded participant from line room (LiveKit Cloud only)
        if self.use_participant_forwarding and self.line_room_name and self.line_source:
            try:
                lkapi = api.LiveKitAPI(
                    url=self.livekit_url,
                    api_key=self.api_key,
                    api_secret=self.api_secret
                )
                try:
                    await lkapi.room.remove_participant(
                        api.RoomParticipantIdentity(
                            room=self.line_room_name,
                            identity=self.home_agent_identity
                        )
                    )
                    logger.info(f"✅ Removed forwarded participant from line room: {self.line_room_name}")
                finally:
                    await lkapi.aclose()
            except Exception as e:
                logger.warning(f"⚠️  Failed to remove forwarded participant from line room: {e}")

        # Disconnect from home room
        if self.home_room:
            await self.home_room.disconnect()

        # Disconnect from line room (non-forwarding path)
        if self.line_room:
            await self.line_room.disconnect()

        logger.info(f"✅ Bridge agent for user {self.user_id} stopped")

        # Log aggregate latency stats for this user's session in the room
        if self.line_id:
            stats = latency_tracer.stats_for_user(self.user_id)
            _log_room_latency_report(self.line_id, self.user_id, stats)


def start_bridge_agent(user_id: str, line_id: str, livekit_url: str, api_key: str, api_secret: str,
                       assemblyai_key: str = None, cartesia_key: str = None, cartesia_voice: str = None,
                       streaming_mode: bool = True, connection_state: str = 'preview',
                       on_disconnect: callable = None, client_stt: bool = False,
                       rvc_mode: bool = False, rvc_service_url: str = None,
                       rvc_voice_name: str = "", rvc_pitch_shift: int = 0):
    """
    Start a bridge agent for a user

    Args:
        user_id: The user ID
        line_id: Line ID for group communication (None if user not in a line)
        livekit_url: LiveKit server URL
        api_key: LiveKit API key
        api_secret: LiveKit API secret
        assemblyai_key: AssemblyAI API key for STT
        cartesia_key: Cartesia API key for TTS
        cartesia_voice: Cartesia voice ID (optional)
        streaming_mode: If True, start TTS on partial transcripts for lower latency (default: True)
        connection_state: Initial connection state - 'preview' (with echo) or 'connected' (default: 'preview')
        on_disconnect: Optional callback invoked when the agent exits (user disconnected from LiveKit)
        client_stt: If True, use client-side speech recognition (Web Speech API) instead of server-side STT
        rvc_mode: If True, use RVC voice conversion instead of STT→TTS pipeline
        rvc_model_path: Path to RVC .pth model file (required when rvc_mode=True)
        rvc_index_path: Path to RVC .index file (optional, improves quality)
        rvc_device: Inference device ("cpu" or "cuda"); GPU strongly recommended
        rvc_pitch_shift: Semitones to shift pitch (0 = no shift)
    """
    # If an agent is already running for this user, stop it first
    with _agents_lock:
        if user_id in running_agents and running_agents[user_id]:
            old_agent = agent_instances.get(user_id)
            if old_agent:
                old_agent.running = False
                logger.info(f"Stopped existing bridge agent for user: {user_id}")
            running_agents.pop(user_id, None)
            agent_instances.pop(user_id, None)

        running_agents[user_id] = True
    
    # Create and start agent in background
    agent = BridgeAgent(user_id, livekit_url, api_key, api_secret,
                       assemblyai_key, cartesia_key, cartesia_voice, streaming_mode, line_id, connection_state,
                       client_stt=client_stt,
                       rvc_mode=rvc_mode, rvc_service_url=rvc_service_url,
                       rvc_voice_name=rvc_voice_name, rvc_pitch_shift=rvc_pitch_shift)
    
    # Store agent instance for later updates
    with _agents_lock:
        agent_instances[user_id] = agent
    
    def run_agent():
        try:
            asyncio.run(agent.start(line_id))
        except Exception as e:
            logger.error(f"Error running bridge agent: {e}", exc_info=True)
        finally:
            # Remove agent participants from LiveKit rooms
            _remove_agent_from_livekit(agent)
            # Clean up user state (remove from line, remove user record)
            if on_disconnect:
                try:
                    on_disconnect()
                except Exception as e:
                    logger.error(f"Error in on_disconnect callback for {user_id}: {e}")
            with _agents_lock:
                running_agents[user_id] = False
                if user_id in agent_instances:
                    del agent_instances[user_id]
    
    # Non-daemon so the worker process stays alive until all active sessions
    # finish during a graceful shutdown (zero-downtime deploy drain window).
    thread = threading.Thread(target=run_agent, daemon=False)
    thread.start()
    
    stream_msg = " [STREAMING]" if streaming_mode else " [COMPLETE UTTERANCES]"
    line_msg = f" in line {line_id}" if line_id else " (no line)"
    state_msg = f" ({connection_state.upper()})"
    logger.info(f"🚀 Started bridge agent for user: {user_id}{state_msg}{stream_msg}{line_msg}")


def stop_bridge_agent(user_id: str):
    """
    Stop a running bridge agent for a user.
    Signals the agent to stop, removes participants from LiveKit rooms,
    and cleans up the tracking state so a new agent can be started.
    """
    with _agents_lock:
        agent = agent_instances.get(user_id)
        if agent:
            agent.running = False
            logger.info(f"Signaled bridge agent to stop for user: {user_id}")

            # Explicitly remove agent participants from LiveKit rooms
            # so they don't linger if the agent thread doesn't clean up in time
            _remove_agent_from_livekit(agent)

        # Clear tracking state so a new agent can be started
        running_agents.pop(user_id, None)
        agent_instances.pop(user_id, None)


def _remove_agent_from_livekit(agent: 'BridgeAgent'):
    """Remove an agent's participants from LiveKit rooms via the API."""
    import asyncio

    if not agent.api_key or not agent.api_secret:
        return

    rooms_to_clean = []

    # Home room participant
    if agent.home_room_name:
        rooms_to_clean.append((agent.home_room_name, agent.home_agent_identity))

    # Line room participant (forwarded or direct connection)
    if agent.line_room_name:
        if agent.use_participant_forwarding:
            # Forwarded participant uses home identity in line room
            rooms_to_clean.append((agent.line_room_name, agent.home_agent_identity))
        else:
            # Direct connection uses line identity
            rooms_to_clean.append((agent.line_room_name, agent.line_agent_identity))

    if not rooms_to_clean:
        return

    async def _do_remove():
        lkapi = api.LiveKitAPI(
            url=agent.livekit_url,
            api_key=agent.api_key,
            api_secret=agent.api_secret
        )
        try:
            for room_name, identity in rooms_to_clean:
                try:
                    await lkapi.room.remove_participant(
                        api.RoomParticipantIdentity(room=room_name, identity=identity)
                    )
                    logger.info(f"Removed {identity} from {room_name}")
                except Exception as e:
                    logger.debug(f"Could not remove {identity} from {room_name}: {e}")
        finally:
            await lkapi.aclose()

    try:
        asyncio.run(_do_remove())
    except Exception as e:
        logger.warning(f"Failed to remove agent participants from LiveKit: {e}")


def notify_agents_new_peer(new_user_id: str, peer_user_ids: Set[str] = None):
    """
    [DEPRECATED] Notify specific agents about a new peer.
    
    This function is kept for backward compatibility but is not needed
    with the line room architecture since agents don't need to know about peers.
    
    Args:
        new_user_id: The ID of the newly joined user
        peer_user_ids: Set of user IDs that should be notified (if None, notify all)
    """
    logger.info(f"notify_agents_new_peer called for {new_user_id} but not needed with line room architecture")


def transition_agent_to_connected(user_id: str):
    """
    Transition an agent from preview to connected state.
    This will stop echo mode and connect to the line room.
    
    Args:
        user_id: The user ID whose agent should transition
        
    Returns:
        True if transition was initiated, False if agent not found
    """
    with _agents_lock:
        agent = agent_instances.get(user_id)
        if not agent:
            logger.warning(f"No agent instance found for user {user_id}")
            return False
    
    # Schedule the transition on the agent's event loop
    try:
        if agent.loop:
            asyncio.run_coroutine_threadsafe(agent.transition_to_connected(), agent.loop)
            logger.info(f"🔄 Scheduled state transition for agent: {user_id}")
            return True
        else:
            logger.error(f"Agent {user_id} has no event loop")
            return False
    except Exception as e:
        logger.error(f"Error scheduling state transition for {user_id}: {e}")
        return False


def notify_all_rooms_deployment():
    """Send a deployment/restart notification to all active rooms.

    Called from the SIGTERM handler so clients can display a reconnect prompt
    before the server stops accepting new connections.
    """
    payload = json.dumps({"type": "deployment"}).encode("utf-8")

    with _agents_lock:
        snapshot = list(agent_instances.values())

    if not snapshot:
        logger.info("Deployment notify: no active agents to notify")
        return

    async def _publish(room: rtc.Room):
        try:
            await room.local_participant.publish_data(payload, reliable=True)
        except Exception as e:
            logger.warning(f"Deployment notify: failed to publish to room {room.name}: {e}")

    futures = []
    for agent in snapshot:
        if agent.loop and agent.home_room:
            futures.append(
                asyncio.run_coroutine_threadsafe(_publish(agent.home_room), agent.loop)
            )

    for f in futures:
        try:
            f.result(timeout=3)
        except Exception as e:
            logger.warning(f"Deployment notify: error waiting for publish: {e}")

    logger.info(f"Deployment notify: sent to {len(futures)} active room(s)")
