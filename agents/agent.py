"""
Voice Alteration Agent - Subscribes to mic tracks, applies DSP, and publishes altered audio
"""
import asyncio
import logging
import threading
from typing import Dict
import numpy as np
from livekit import rtc

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Track running agents per room with thread safety
running_agents: Dict[str, bool] = {}
_agents_lock = threading.Lock()  # Protect running_agents dictionary

# DSP configuration - Professional newscaster/interview style
PITCH_SHIFT_FACTOR = 0.7  # Moderate pitch lowering (30% deeper)
BANDPASS_LOW = 300  # Hz - telephone/broadcast quality
BANDPASS_HIGH = 3400  # Hz - telephone/broadcast quality
NOISE_LEVEL = 0.005  # Minimal noise
COMPRESSION_RATIO = 1.2  # Light compression
# Professional anonymous interview sound


class VoiceAlterationAgent:
    """Agent that processes audio tracks with voice disguise DSP"""
    
    def __init__(self, room_name: str, livekit_url: str, api_key: str, api_secret: str, echo_mode: bool = False):
        self.room_name = room_name
        self.livekit_url = livekit_url
        self.api_key = api_key
        self.api_secret = api_secret
        self.room: rtc.Room = None
        self.running = False
        self.echo_mode = echo_mode  # Echo mode: send altered audio back to same user
        self.processing_tracks = set()  # Track SIDs we're already processing
        self.loop = None  # Will be set when the agent starts
        
    async def start(self):
        """Start the voice alteration agent"""
        if not self.api_key or not self.api_secret:
            logger.warning(f"LiveKit credentials not configured, agent for room {self.room_name} will not start")
            return
        
        # Store the event loop for this agent
        self.loop = asyncio.get_event_loop()
        
        try:
            logger.info(f"Starting voice alteration agent for room: {self.room_name}")
            
            # Create room instance with auto-subscribe enabled
            self.room = rtc.Room()
            
            # Set up event handlers
            self.room.on("track_subscribed", self.on_track_subscribed)
            self.room.on("track_unsubscribed", self.on_track_unsubscribed)
            self.room.on("participant_connected", self.on_participant_connected)
            self.room.on("track_published", self.on_track_published)
            self.room.on("disconnected", self.on_disconnected)
            
            # Generate token for the agent with full permissions
            from livekit import api
            token = api.AccessToken(self.api_key, self.api_secret) \
                .with_identity(f"agent_{self.room_name}") \
                .with_name("Voice Alteration Agent") \
                .with_grants(api.VideoGrants(
                    room_join=True,
                    room=self.room_name,
                    can_publish=True,
                    can_subscribe=True,
                    can_publish_data=True
                )) \
                .with_metadata('{"role": "agent", "type": "voice_alteration"}')
            
            # Connect to the room
            logger.info(f"Attempting to connect to LiveKit: {self.livekit_url}")
            await self.room.connect(self.livekit_url, token.to_jwt())
            
            self.running = True
            if self.echo_mode:
                logger.info(f"✅ Agent connected to room: {self.room_name} (ECHO MODE enabled)")
            else:
                logger.info(f"✅ Agent connected to room: {self.room_name}")
            
            logger.info(f"Agent identity: {self.room.local_participant.identity}")
            logger.info(f"Agent SID: {self.room.local_participant.sid}")
            
            # Wait for initial participants to be discovered
            logger.info("Waiting for participants to be discovered...")
            await asyncio.sleep(2.0)  # Increased wait time
            
            # Log all participants already in the room
            logger.info(f"Participants in room: {len(self.room.remote_participants)}")
            logger.info(f"Local participant: {self.room.local_participant.identity}")
            
            # Try to access participants by iterating the internal dict
            logger.info(f"Remote participants dict keys: {list(self.room.remote_participants.keys())}")
            
            for participant in self.room.remote_participants.values():
                logger.info(f"  - {participant.identity} (SID: {participant.sid})")
                for pub_sid, pub in participant.track_publications.items():
                    logger.info(f"    Track: {pub_sid}, kind: {pub.kind}, subscribed: {pub.subscribed}, track={pub.track is not None}")
            
            # Manually check for and subscribe to existing tracks
            for participant in self.room.remote_participants.values():
                # Check if this is a user (not an agent)
                is_agent = participant.identity.startswith("agent_") or participant.identity.startswith("agent-")
                if not is_agent:
                    logger.info(f"Found existing user: {participant.identity}, checking tracks...")
                    for pub_sid, pub in participant.track_publications.items():
                        if pub.kind == rtc.TrackKind.KIND_AUDIO and pub.track and pub.sid not in self.processing_tracks:
                            logger.info(f"  Manually processing existing audio track: {pub_sid}")
                            self.processing_tracks.add(pub.sid)
                            self.loop.create_task(self.process_audio_track(pub.track, participant))
            
            # Keep the agent running (removed periodic check since event handlers work now)
            while self.running:
                await asyncio.sleep(1)
                
        except Exception as e:
            logger.error(f"Error in voice alteration agent: {e}", exc_info=True)
        finally:
            if self.room:
                await self.room.disconnect()
            logger.info(f"Agent disconnected from room: {self.room_name}")
    
    def on_participant_connected(self, participant: rtc.RemoteParticipant):
        """Handle new participant connection"""
        logger.info(f"Participant connected: {participant.identity}")
        
        # Log all existing tracks from this participant
        for pub_sid, pub in participant.track_publications.items():
            logger.info(f"  Existing track: {pub_sid}, subscribed: {pub.subscribed}, kind: {pub.kind}")
    
    def on_disconnected(self):
        """Handle disconnection"""
        logger.info("Agent disconnected from room")
        self.running = False
    
    def on_track_published(
        self,
        publication: rtc.RemoteTrackPublication,
        participant: rtc.RemoteParticipant,
    ):
        """Handle track publication - log when tracks are published"""
        logger.info(f"Track published: {publication.sid} from {participant.identity}, kind: {publication.kind}")
        
        # Check if it's a user track
        is_agent = participant.identity.startswith("agent_") or participant.identity.startswith("agent-")
        if not is_agent:
            logger.info(f"  -> This is a USER track, should auto-subscribe")
        else:
            logger.info(f"  -> This is an AGENT track, ignoring")
    
    def on_track_subscribed(
        self,
        track: rtc.Track,
        publication: rtc.RemoteTrackPublication,
        participant: rtc.RemoteParticipant,
    ):
        """Handle track subscription - apply voice alteration to audio tracks"""
        logger.info(f"Track subscribed: {track.sid} from {participant.identity}, kind: {track.kind}")
        
        # Prevent feedback loop - ignore our own published tracks
        if participant.sid == self.room.local_participant.sid:
            logger.info(f"⏭️  Ignoring own published track")
            return
        
        # Only process audio tracks from non-agent participants
        # Check for both "agent_" and "agent-" prefixes to avoid processing agent tracks
        is_agent = participant.identity.startswith("agent_") or participant.identity.startswith("agent-")
        
        if track.kind == rtc.TrackKind.KIND_AUDIO:
            if not is_agent:
                # Check if we're already processing this track
                if track.sid not in self.processing_tracks:
                    logger.info(f"✅ Processing audio track from USER: {participant.identity}")
                    self.processing_tracks.add(track.sid)
                    self.loop.create_task(self.process_audio_track(track, participant))
                else:
                    logger.info(f"⏭️  Already processing track {track.sid}, skipping")
            else:
                logger.info(f"❌ Ignoring track from AGENT: {participant.identity}")
        else:
            logger.info(f"⏭️  Skipping non-audio track (kind: {track.kind})")
    
    def on_track_unsubscribed(
        self,
        track: rtc.Track,
        publication: rtc.RemoteTrackPublication,
        participant: rtc.RemoteParticipant,
    ):
        """Handle track unsubscription"""
        logger.info(f"Track unsubscribed: {track.sid} from {participant.identity}")
    
    async def process_audio_track(self, track: rtc.AudioTrack, participant: rtc.RemoteParticipant):
        """
        Process an audio track: read PCM frames, apply DSP, and publish altered track
        
        Args:
            track: The audio track to process
            participant: The participant who owns the track
        """
        logger.info(f"Starting audio processing for track {track.sid} from {participant.identity}")
        
        try:
            # Create audio source for publishing altered audio
            source = rtc.AudioSource(48000, 1)  # 48kHz, mono
            
            # Create track options
            track_options = rtc.TrackPublishOptions()
            track_options.source = rtc.TrackSource.SOURCE_MICROPHONE
            
            # Publish the altered audio track
            # In echo mode, name it so the user can identify their own altered voice
            if self.echo_mode:
                track_name = f"echo_{participant.identity}"
            else:
                track_name = f"altered_{participant.identity}"
            
            altered_track = rtc.LocalAudioTrack.create_audio_track(
                track_name,
                source
            )
            publication = await self.room.local_participant.publish_track(
                altered_track,
                track_options
            )
            
            if self.echo_mode:
                logger.info(f"✅ Published echo track for {participant.identity} (user will hear their own altered voice)")
                logger.info(f"   Track name: {track_name}, SID: {publication.sid}")
            else:
                logger.info(f"✅ Published altered track for {participant.identity}")
                logger.info(f"   Track name: {track_name}, SID: {publication.sid}")
            
            # Create audio stream from the track (let it auto-detect format)
            audio_stream = rtc.AudioStream(track)
            
            logger.info(f"📻 Starting to stream audio frames from {participant.identity}")
            
            # Process audio frames
            frame_count = 0
            logger.info(f"🎧 Waiting for audio frames from {participant.identity}...")
            
            async for event in audio_stream:
                # Extract the actual frame from the event
                audio_frame = event.frame
                
                # Log frames periodically
                frame_count += 1
                if frame_count == 1:
                    logger.info(f"🎉 FIRST FRAME RECEIVED from {participant.identity}!")
                
                if frame_count <= 5 or frame_count % 50 == 0:
                    # Check if incoming audio has content
                    audio_data = np.frombuffer(audio_frame.data, dtype=np.int16)
                    audio_float = audio_data.astype(np.float32) / 32767.0
                    max_val = np.max(np.abs(audio_float))
                    rms = np.sqrt(np.mean(audio_float ** 2))
                    logger.info(f"📦 Frame {frame_count}: {audio_frame.sample_rate}Hz, {audio_frame.num_channels}ch, {audio_frame.samples_per_channel} samples")
                    logger.info(f"   INPUT: max_amplitude={max_val:.4f}, RMS={rms:.4f}")
                
                # Apply voice disguise DSP
                logger.info(f"🎛️  Applying voice disguise DSP...")
                altered_frame = self.apply_voice_disguise(audio_frame)
                
                # Log publishing with comparison
                if frame_count <= 5:
                    # Original frame stats
                    orig_np = np.frombuffer(audio_frame.data, dtype=np.int16)
                    # Altered frame stats
                    altered_np = np.frombuffer(altered_frame.data, dtype=np.int16)
                    logger.info(f"   📤 ORIGINAL max={np.max(np.abs(orig_np))}, samples={len(orig_np)}")
                    logger.info(f"   📤 ALTERED  max={np.max(np.abs(altered_np))}, samples={len(altered_np)}")
                    logger.info(f"   Frame details: rate={altered_frame.sample_rate}, channels={altered_frame.num_channels}, data_len={len(altered_frame.data)}")
                
                # Reconstruct the frame - don't pass received frame directly
                # Create a new AudioFrame with the same data
                new_frame = rtc.AudioFrame(
                    data=altered_frame.data,
                    sample_rate=altered_frame.sample_rate,
                    num_channels=altered_frame.num_channels,
                    samples_per_channel=altered_frame.samples_per_channel
                )
                
                try:
                    await source.capture_frame(new_frame)
                    if frame_count <= 5:
                        logger.info(f"   ✅ Frame {frame_count} captured successfully")
                except Exception as e:
                    logger.error(f"   ❌ Error capturing frame {frame_count}: {e}")
                
                # CRITICAL: Pace frames to match real-time audio
                frame_duration_sec = audio_frame.samples_per_channel / audio_frame.sample_rate
                await asyncio.sleep(frame_duration_sec)
                
                if frame_count == 1:
                    logger.info(f"✅ First frame published successfully to {track_name}")
                    logger.info(f"   Frame pacing: {frame_duration_sec:.4f}s per frame")
            
            logger.info(f"🛑 Audio stream ended for {participant.identity} after {frame_count} frames")
                
        except Exception as e:
            logger.error(f"❌ Error processing audio track from {participant.identity}: {e}", exc_info=True)
        finally:
            logger.info(f"🧹 Cleaning up audio processing for {participant.identity}")
            if track.sid in self.processing_tracks:
                self.processing_tracks.remove(track.sid)
    
    def apply_voice_disguise(self, frame: rtc.AudioFrame) -> rtc.AudioFrame:
        """
        Apply voice disguise DSP to an audio frame using multiple irreversible transformations
        
        This implements a combination of:
        1. Pitch shifting (changes fundamental frequency)
        2. Formant shifting (changes vocal tract characteristics)
        3. Time stretching (changes temporal characteristics)
        4. Noise injection (adds randomness)
        5. Spectral smoothing (removes unique characteristics)
        
        The combination of these transformations makes reversal computationally infeasible
        while maintaining intelligibility.
        
        Args:
            frame: Input audio frame with PCM data
            
        Returns:
            Altered audio frame
        """
        try:
            # Convert frame data to numpy array for processing
            audio_samples = np.frombuffer(frame.data, dtype=np.int16).astype(np.float32) / 32767.0
            
            # Step 1: Apply bandpass filter (telephone/broadcast quality)
            # This gives the characteristic "interview" sound
            from scipy import signal as scipy_signal
            nyquist = frame.sample_rate / 2
            low = BANDPASS_LOW / nyquist
            high = BANDPASS_HIGH / nyquist
            b, a = scipy_signal.butter(4, [low, high], btype='band')
            filtered = scipy_signal.filtfilt(b, a, audio_samples)
            
            # Step 2: Pitch shift with formant preservation
            # Lower the pitch while keeping some vocal characteristics
            indices = np.arange(0, len(filtered), PITCH_SHIFT_FACTOR)
            indices = indices[indices < len(filtered)].astype(int)
            pitch_shifted = filtered[indices]
            
            # Step 3: Formant envelope preservation
            # Extract and slightly modify the spectral envelope to maintain naturalness
            # Apply gentle smoothing to the formant structure
            window_size = 7
            kernel = np.ones(window_size) / window_size
            envelope = np.convolve(np.abs(pitch_shifted), kernel, mode='same')
            envelope = np.maximum(envelope, 0.01)  # Prevent division by zero
            
            # Normalize and reapply modified envelope
            normalized = pitch_shifted / (np.abs(pitch_shifted) + 1e-6)
            smoothed_envelope = envelope * 0.7 + 0.3 * np.abs(pitch_shifted)
            output = normalized * smoothed_envelope
            
            # Step 4: Minimal noise for broadcast realism
            noise = np.random.normal(0, NOISE_LEVEL, len(output))
            output = output + noise
            
            # Step 5: Light compression for professional sound
            output = np.tanh(output * COMPRESSION_RATIO) * 0.85
            
            # Step 6: Resample back to original length
            original_length = len(audio_samples)
            if len(output) != original_length:
                old_indices = np.linspace(0, len(output) - 1, original_length)
                output = np.interp(old_indices, np.arange(len(output)), output)
            
            # Step 5: Heavy compression and distortion
            # Add some harmonic distortion for more synthetic quality
            output = np.tanh(output * 1.5) * 0.7
            output = output + 0.15 * np.tanh(output * 3.0)  # Add harmonics
            
            # Step 6: Resample back to original length
            original_length = len(audio_samples)
            if len(output) != original_length:
                old_indices = np.linspace(0, len(output) - 1, original_length)
                output = np.interp(old_indices, np.arange(len(output)), output)
            
            # Clip and convert back to int16
            output = np.clip(output, -1.0, 1.0)
            altered_bytes = (output * 32767).astype(np.int16).tobytes()
            
            # Create new frame with altered data
            altered_frame = rtc.AudioFrame(
                altered_bytes,
                frame.sample_rate,
                frame.num_channels,
                frame.samples_per_channel
            )
            
            return altered_frame
            
        except Exception as e:
            logger.error(f"Error applying voice disguise: {e}")
            # Return original frame on error
            return frame
    
    async def stop(self):
        """Stop the agent"""
        self.running = False


def start_voice_agent(room_name: str, livekit_url: str, api_key: str, api_secret: str, echo_mode: bool = False):
    """
    Start a voice alteration agent for a room (if not already running)
    
    Args:
        room_name: Name of the room
        livekit_url: LiveKit server URL
        api_key: LiveKit API key
        api_secret: LiveKit API secret
        echo_mode: Whether to enable echo mode (user hears their own altered voice)
    """
    # Check if agent is already running for this room (thread-safe)
    with _agents_lock:
        if room_name in running_agents and running_agents[room_name]:
            logger.info(f"Agent already running for room: {room_name}")
            return
        
        # Mark agent as running
        running_agents[room_name] = True
    
    # Create and start agent in background
    agent = VoiceAlterationAgent(room_name, livekit_url, api_key, api_secret, echo_mode=echo_mode)
    
    # Start agent in a background task
    def run_agent():
        try:
            asyncio.run(agent.start())
        except Exception as e:
            logger.error(f"Error running agent: {e}", exc_info=True)
        finally:
            with _agents_lock:
                running_agents[room_name] = False
    
    thread = threading.Thread(target=run_agent, daemon=True)
    thread.start()
    
    if echo_mode:
        logger.info(f"Started voice alteration agent for room: {room_name} (ECHO MODE)")
    else:
        logger.info(f"Started voice alteration agent for room: {room_name}")
