#!/usr/bin/env python3
"""
Alterline CLI - Command-line interface for testing voice alteration
"""
import argparse
import asyncio
import os
import sys
import random
import string
import signal
from typing import Optional
import requests
from livekit import rtc
from livekit.rtc import AudioFrame, AudioSource

# Import audio handling
try:
    import sounddevice as sd
    import numpy as np
    HAS_AUDIO = True
except ImportError:
    HAS_AUDIO = False
    print("Warning: sounddevice not installed. Install with: pip install sounddevice")


class AlterlineCLI:
    """CLI client for Alterline voice alteration service"""
    
    def __init__(self, server_url: str = "http://localhost:5000"):
        self.server_url = server_url
        self.room: Optional[rtc.Room] = None  # User's private room
        self.line_room: Optional[rtc.Room] = None  # Line room (for listening to peers)
        self.audio_source: Optional[AudioSource] = None
        self.running = False
        self.loop = None  # Will be set when connecting to LiveKit
        self.user_id = None  # Will be set when connecting
        self.connection_state = 'preview'  # preview or connected
        
    def connect_user(self, user_id: str, line_id: str = None, connection_state: str = 'connected') -> dict:
        """Connect a user to the system (new architecture)
        
        Args:
            user_id: User ID
            line_id: Optional line ID to join
            connection_state: Connection state - 'preview' (echo enabled) or 'connected' (default: 'connected')
        """
        payload = {
            "user_id": user_id,
            "connection_state": connection_state
        }
        
        # Add line_id if provided
        if line_id:
            payload["line_id"] = line_id
        
        response = requests.post(
            f"{self.server_url}/api/users/connect",
            json=payload,
            headers={"Content-Type": "application/json"}
        )
        
        if response.status_code != 200:
            raise Exception(f"Failed to connect: {response.text}")
        
        return response.json()
    
    def create_line(self, user_id: str) -> dict:
        """Create a new line for grouping users"""
        response = requests.post(
            f"{self.server_url}/api/lines/create",
            json={"user_id": user_id},
            headers={"Content-Type": "application/json"}
        )
        
        if response.status_code != 201:
            raise Exception(f"Failed to create line: {response.text}")
        
        return response.json()
    
    def join_line(self, user_id: str, line_id: str) -> dict:
        """Join an existing line"""
        response = requests.post(
            f"{self.server_url}/api/lines/{line_id}/join",
            json={"user_id": user_id},
            headers={"Content-Type": "application/json"}
        )
        
        if response.status_code != 200:
            raise Exception(f"Failed to join line: {response.text}")
        
        return response.json()
    
    def enter_room(self, user_id: str) -> dict:
        """Transition from preview to connected state"""
        response = requests.post(
            f"{self.server_url}/api/users/{user_id}/enter-room",
            json={},
            headers={"Content-Type": "application/json"}
        )
        
        if response.status_code != 200:
            raise Exception(f"Failed to enter room: {response.text}")
        
        return response.json()
    
    async def connect_to_livekit(self, livekit_url: str, token: str, user_id: str, line_token: str = None, line_room_name: str = None, connection_state: str = 'preview'):
        """Connect to LiveKit rooms and handle audio
        
        Args:
            livekit_url: LiveKit server URL
            token: Token for user's private room
            user_id: User ID
            line_token: Optional token for line room
            line_room_name: Optional line room name
            connection_state: Connection state - 'preview' or 'connected'
        """
        print(f"\n🔌 Connecting to LiveKit...")
        
        # Store the event loop and user info
        self.loop = asyncio.get_event_loop()
        self.user_id = user_id
        self.connection_state = connection_state
        
        # Connect to user's private room (for publishing microphone)
        self.room = rtc.Room()
        
        # Set up event handlers
        self.room.on("track_subscribed", self.on_track_subscribed)
        self.room.on("track_unsubscribed", self.on_track_unsubscribed)
        self.room.on("track_published", self.on_track_published)
        self.room.on("participant_connected", self.on_participant_connected)
        self.room.on("participant_disconnected", self.on_participant_disconnected)
        self.room.on("active_speakers_changed", self.on_active_speakers_changed)
        
        # Connect to private room
        await self.room.connect(livekit_url, token)
        print(f"✅ Connected to private room: user:{user_id}")
        print(f"   Your identity: {self.room.local_participant.identity}")
        
        # Connect to line room if provided (for subscribing to synthetic audio)
        if line_token and line_room_name:
            print(f"\n🔌 Connecting to line room: {line_room_name}...")
            self.line_room = rtc.Room()
            
            # Set up event handlers for line room
            self.line_room.on("track_subscribed", self.on_line_track_subscribed)
            self.line_room.on("participant_connected", self.on_line_participant_connected)
            
            await self.line_room.connect(livekit_url, line_token)
            print(f"✅ Connected to line room: {line_room_name}")
        else:
            self.line_room = None
            print(f"\n⚠️  Not in a line - you won't hear other users")
        
        # Wait a moment for participants to be discovered
        print(f"\n⏳ Waiting for agent to join...")
        for i in range(10):  # Wait up to 10 seconds
            await asyncio.sleep(1.0)
            
            # Log all participants currently in the room
            agent_found = False
            print(f"\n👥 Participants in private room (check {i+1}/10):")
            print(f"   Total remote participants: {len(self.room.remote_participants)}")
            for participant in self.room.remote_participants.values():
                is_agent = participant.identity.startswith("agent:")
                participant_type = "AGENT" if is_agent else "USER"
                print(f"   - {participant.identity} ({participant_type})")
                print(f"     Tracks: {len(participant.track_publications)}")
                for pub_sid, pub in participant.track_publications.items():
                    kind_str = pub.kind.name if hasattr(pub.kind, 'name') else str(pub.kind)
                    print(f"       * {kind_str}: {pub_sid}, subscribed={pub.subscribed}")
                if is_agent:
                    agent_found = True
            
            if agent_found:
                print(f"✅ Agent found!")
                break
            
            if i < 9:
                print(f"   No agent yet, waiting...")
        
        if not agent_found:
            print(f"\n⚠️  WARNING: Agent did not join after 10 seconds")
            print(f"   Check server logs for agent connection errors")
        
        # Start publishing microphone if available
        if HAS_AUDIO:
            await self.start_microphone()
        else:
            print("⚠️  Microphone disabled (sounddevice not installed)")
        
        self.running = True
        
        print("\n📡 Session Information:")
        print(f"   User ID: {user_id}")
        print(f"   Status: Connected")
        print(f"   Connection State: {connection_state}")
        print(f"   Audio: {'Enabled' if HAS_AUDIO else 'Disabled'}")
        
        # Show state-specific instructions
        if connection_state == 'preview':
            print("\n🎧 PREVIEW MODE - You are hearing your own altered voice (echo)")
            print("   This is to confirm your voice sounds correct.")
            if line_room_name:
                print("   Others in the line CANNOT hear you yet.")
                print("\n   ⏎  Press ENTER to enter the full room and be heard by others")
                print("   🚪 Or press Ctrl+C to exit\n")
            else:
                print("   You are not in a line.")
                print("\n   (Press Ctrl+C to exit)\n")
        else:
            print("\n🎤 CONNECTED - Others can now hear your altered voice")
            print("   (Press Ctrl+C to exit)\n")
        
        # Keep running until interrupted
        try:
            # In preview mode with a line, monitor for enter key to transition
            if connection_state == 'preview' and line_room_name:
                # Start a task to monitor stdin for Enter key
                self.loop.create_task(self._monitor_enter_key())
            
            while self.running:
                await asyncio.sleep(0.1)
        except KeyboardInterrupt:
            print("\n\n👋 Disconnecting...")
        finally:
            await self.disconnect()
    
    async def start_microphone(self):
        """Start capturing microphone and publishing to LiveKit"""
        try:
            # Create audio source
            self.audio_source = rtc.AudioSource(48000, 1)  # 48kHz, mono
            
            # Create and publish audio track
            track = rtc.LocalAudioTrack.create_audio_track("microphone", self.audio_source)
            options = rtc.TrackPublishOptions()
            options.source = rtc.TrackSource.SOURCE_MICROPHONE
            
            await self.room.local_participant.publish_track(track, options)
            print("🎤 Microphone published")
            
            # Start audio capture in background
            self.loop.create_task(self.capture_audio())
            
        except Exception as e:
            print(f"❌ Failed to start microphone: {e}")
    
    async def capture_audio(self):
        """Capture audio from microphone and send to LiveKit"""
        def audio_callback(indata, frames, time, status):
            if status:
                print(f"Audio status: {status}")
            
            # Convert to int16 and send to LiveKit
            audio_data = (indata * 32767).astype(np.int16)
            frame = AudioFrame(
                audio_data.tobytes(),
                48000,  # sample_rate
                1,      # num_channels
                frames  # samples_per_channel
            )
            
            # Schedule frame capture
            self.loop.create_task(self.audio_source.capture_frame(frame))
        
        # Start audio stream
        with sd.InputStream(
            channels=1,
            samplerate=48000,
            callback=audio_callback,
            blocksize=960  # 20ms at 48kHz
        ):
            while self.running:
                await asyncio.sleep(0.1)
    
    def on_track_published(
        self,
        publication: rtc.RemoteTrackPublication,
        participant: rtc.RemoteParticipant
    ):
        """Handle track publication"""
        is_agent = participant.identity.startswith("agent:")
        participant_type = "AGENT" if is_agent else "USER"
        print(f"📢 Track published by {participant_type}: {participant.identity}")
        
        # Handle kind - could be int or enum
        kind_str = publication.kind.name if hasattr(publication.kind, 'name') else str(publication.kind)
        print(f"   Track: {kind_str}, SID: {publication.sid}")
        if hasattr(publication, 'name'):
            print(f"   Name: {publication.name}")
    
    def on_participant_connected(self, participant: rtc.RemoteParticipant):
        """Handle participant connection"""
        if participant.identity.startswith("agent:"):
            print(f"🤖 Voice alteration agent connected: {participant.identity}")
            print(f"   Agent has {len(participant.track_publications)} tracks")
        else:
            print(f"👤 Participant connected: {participant.identity}")
    
    def on_participant_disconnected(self, participant: rtc.RemoteParticipant):
        """Handle participant disconnection"""
        print(f"👋 Participant disconnected: {participant.identity}")
    
    def on_track_subscribed(
        self,
        track: rtc.Track,
        publication: rtc.RemoteTrackPublication,
        participant: rtc.RemoteParticipant
    ):
        """Handle track subscription"""
        if track.kind == rtc.TrackKind.KIND_AUDIO:
            print(f"🔊 Subscribed to audio track from: {participant.identity}")
            print(f"   Track SID: {track.sid}, Name: {publication.name if hasattr(publication, 'name') else 'unknown'}")
            
            # Start playing the audio
            if HAS_AUDIO:
                self.loop.create_task(self.play_audio_track(track, participant))
            else:
                print(f"   ⚠️  Audio playback disabled (sounddevice not installed)")
    
    def on_track_unsubscribed(
        self,
        track: rtc.Track,
        publication: rtc.RemoteTrackPublication,
        participant: rtc.RemoteParticipant
    ):
        """Handle track unsubscription"""
        print(f"🔇 Unsubscribed from track: {participant.identity}")
    
    def on_active_speakers_changed(self, speakers):
        """Handle active speakers change"""
        if speakers:
            for speaker in speakers:
                print(f"🗣️  Speaking: {speaker.identity}")
    
    def on_line_participant_connected(self, participant: rtc.RemoteParticipant):
        """Handle participant connection in line room"""
        if participant.identity.startswith("agent:"):
            print(f"🤖 [Line Room] Agent connected: {participant.identity}")
        else:
            print(f"👤 [Line Room] User connected: {participant.identity}")
    
    def on_line_track_subscribed(
        self,
        track: rtc.Track,
        publication: rtc.RemoteTrackPublication,
        participant: rtc.RemoteParticipant
    ):
        """Handle track subscription in line room"""
        if track.kind == rtc.TrackKind.KIND_AUDIO:
            # Filter out our own agent's audio to prevent hearing ourselves
            my_agent_identity = f"agent:{self.user_id}:line"
            if participant.identity == my_agent_identity:
                print(f"🔇 [Line Room] Ignoring own agent audio: {participant.identity}")
                return
            
            print(f"🔊 [Line Room] Subscribed to audio from: {participant.identity}")
            
            # Start playing the audio
            if HAS_AUDIO:
                self.loop.create_task(self.play_audio_track(track, participant))
            else:
                print(f"   ⚠️  Audio playback disabled (sounddevice not installed)")
    
    async def play_audio_track(self, track: rtc.AudioTrack, participant: rtc.RemoteParticipant):
        """Play audio from a track"""
        print(f"🎧 Starting audio playback from: {participant.identity}")
        
        audio_stream = rtc.AudioStream(track)
        
        frame_count = 0
        output_stream = None
        
        try:
            print(f"   Waiting for audio frames...")
            async for event in audio_stream:
                frame = event.frame
                frame_count += 1
                
                # Initialize output stream on first frame
                if output_stream is None:
                    output_stream = sd.OutputStream(
                        samplerate=frame.sample_rate,
                        channels=frame.num_channels,
                        dtype="float32",
                        blocksize=frame.samples_per_channel,
                    )
                    output_stream.start()
                    
                    print(
                        f"   🔊 Output stream started: "
                        f"{frame.sample_rate}Hz, {frame.num_channels}ch"
                    )
                
                # Convert audio frame to numpy array
                audio_data = np.frombuffer(frame.data, dtype=np.int16)
                audio_float = audio_data.astype(np.float32) / 32767.0
                
                # Reshape for multi-channel if needed
                if frame.num_channels > 1:
                    audio_float = audio_float.reshape(-1, frame.num_channels)
                
                # Log audio levels for first few frames
                if frame_count <= 5 or frame_count % 100 == 0:
                    max_val = np.max(np.abs(audio_float))
                    rms = np.sqrt(np.mean(audio_float ** 2))
                    print(f"   📊 Frame {frame_count}: max={max_val:.4f}, RMS={rms:.4f}")
                
                if frame_count == 1:
                    print(f"   🎉 FIRST AUDIO FRAME PLAYED!")
                
                # Write to continuous output stream
                output_stream.write(audio_float)
            
            print(f"   🛑 Audio stream ended after {frame_count} frames")
                
        except Exception as e:
            print(f"❌ Playback error: {e}")
            import traceback
            traceback.print_exc()
        finally:
            if output_stream:
                output_stream.stop()
                output_stream.close()
                print(f"   🔇 Output stream closed")
    
    async def disconnect(self):
        """Disconnect from LiveKit"""
        self.running = False
        if self.room:
            await self.room.disconnect()
            print("✅ Disconnected from private room")
        if self.line_room:
            await self.line_room.disconnect()
            print("✅ Disconnected from line room")
    
    async def _monitor_enter_key(self):
        """Monitor for Enter key press to transition to connected state
        
        Note: This uses input() in an executor which can block during shutdown.
        For production, consider using aioconsole or a non-blocking input method.
        """
        try:
            # Run in executor to avoid blocking
            loop = asyncio.get_event_loop()
            
            while self.running and self.connection_state == 'preview':
                # Use wait_for with timeout to allow graceful shutdown
                try:
                    await asyncio.wait_for(
                        loop.run_in_executor(None, input),
                        timeout=1.0  # Check every second if we should stop
                    )
                    
                    if self.connection_state == 'preview':
                        # User pressed Enter, transition to connected
                        print("\n🔄 Entering full room...")
                        try:
                            result = self.enter_room(self.user_id)
                            self.connection_state = 'connected'
                            print(f"✅ {result['message']}")
                            print("🎤 Others can now hear your altered voice!")
                            print("   (Press Ctrl+C to exit)\n")
                            break
                        except Exception as e:
                            print(f"❌ Failed to enter room: {e}")
                            print("   Staying in preview mode. Press Enter to try again.\n")
                except asyncio.TimeoutError:
                    # Timeout - continue loop to check if we should stop
                    continue
        except asyncio.CancelledError:
            # Task was cancelled - exit gracefully
            pass
        except Exception as e:
            # Silently ignore other errors (e.g., if we disconnect)
            pass


def main():
    """Main CLI entry point"""
    parser = argparse.ArgumentParser(
        description="Alterline CLI - Voice alteration testing tool",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Connect with a specific user ID
  python alterline.py connect --user alice
  
  # Create a line and connect
  python alterline.py connect --user alice --create-line
  
  # Join an existing line
  python alterline.py connect --user bob --line abc123def
  
  # Connect with echo mode (hear your own altered voice)
  python alterline.py connect --user alice --echo
  
  # Specify custom server
  python alterline.py connect --user alice --server http://example.com:5000
  
  # Auto-generate a random user ID
  python alterline.py connect --echo
        """
    )
    
    parser.add_argument(
        "action",
        choices=["connect"],
        help="Action to perform (connect to the system)"
    )
    
    parser.add_argument(
        "--user",
        help="User ID (alphanumeric, 3-50 chars). If not provided, a random ID will be generated."
    )
    
    parser.add_argument(
        "--server",
        default="http://localhost:5000",
        help="Alterline server URL (default: http://localhost:5000)"
    )
    
    parser.add_argument(
        "--echo",
        action="store_true",
        help="Enable echo mode (hear your own altered voice for testing)"
    )
    
    parser.add_argument(
        "--create-line",
        action="store_true",
        help="Create a new line for grouping users"
    )
    
    parser.add_argument(
        "--line",
        help="Line ID to join (connect to communicate only with users in this line)"
    )
    
    args = parser.parse_args()
    
    # Validate mutually exclusive options
    if args.create_line and args.line:
        print("❌ Error: Cannot use both --create-line and --line together")
        sys.exit(1)
    
    # Generate user ID if not provided
    if not args.user:
        # Generate random user ID: "user_" + 8 random alphanumeric chars
        random_id = ''.join(random.choices(string.ascii_lowercase + string.digits, k=8))
        user_id = f"user_{random_id}"
    else:
        user_id = args.user
    
    # Create CLI instance
    cli = AlterlineCLI(server_url=args.server)
    
    print("🎭 Alterline Voice Alteration CLI")
    print("=" * 50)
    
    line_id = None
    
    try:
        # Handle line creation if requested
        if args.create_line:
            print(f"\n🎯 Creating a new line...")
            line_result = cli.create_line(user_id)
            line_id = line_result['line_id']
            print(f"✅ Line created: {line_id}")
            print(f"   Share this line ID with others to join your group")
        elif args.line:
            line_id = args.line
            print(f"\n🎯 Joining line: {line_id}")
        
        # Connect user
        print(f"\n📝 Connecting as user: {user_id}")
        
        # Determine connection state based on echo flag
        connection_state = 'preview' if args.echo else 'connected'
        
        if args.echo:
            print("   🔄 Preview mode enabled (you will hear your own altered voice)")
        if line_id:
            print(f"   📞 Connecting to line: {line_id}")
        
        result = cli.connect_user(user_id, line_id=line_id, connection_state=connection_state)
        
        print(f"✅ {result['message']}")
        print(f"   User ID: {result['user_id']}")
        print(f"   Private Room: {result['room_name']}")
        print(f"   Assigned Voice: {result['voice_id']}")
        
        # Show line info
        if 'line_id' in result:
            print(f"📞 Line: {result['line_id']}")
        
        # Show connection state
        result_connection_state = result.get('connection_state', 'unknown')
        if result_connection_state == 'preview':
            print("🔄 Preview mode - you will hear your own altered voice (echo)")
        elif result_connection_state == 'connected':
            print("✅ Connected mode - bridging to line room")
        
        # Show peer count
        peer_count = result.get('peer_count', 0)
        if peer_count > 0:
            print(f"👥 Connected to {peer_count} peer(s) in your line")
        else:
            if line_id:
                print("👤 No other users in your line (you're alone)")
            else:
                print("👤 Not in any line (you're alone)")
        
        # Extract connection details
        token = result.get("token", "")
        livekit_url = result.get("livekit_url", "")
        line_token = result.get("line_token")
        line_room_name = result.get("line_room_name")
        connection_state = result.get("connection_state", "preview")
        
        if not token or not livekit_url:
            print("⚠️  No LiveKit credentials returned. Server may not be configured.")
            print("    To test with LiveKit, configure LIVEKIT_* environment variables.")
            sys.exit(0)
        
        # Connect to LiveKit
        asyncio.run(cli.connect_to_livekit(livekit_url, token, user_id, line_token, line_room_name, connection_state))
        
    except KeyboardInterrupt:
        print("\n\n👋 Interrupted by user")
        sys.exit(0)
    except Exception as e:
        print(f"\n❌ Error: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
