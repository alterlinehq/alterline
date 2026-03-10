#!/usr/bin/env python3
"""
Alterline End-to-End Latency Benchmark

Two real users join the same line:
  User A  connects to their home room and plays a WAV file as their mic.
  User B  connects to the line room and listens.

Measures: time from User A's first audio frame sent to LiveKit
          → User B receives first TTS audio frame in the line room.

Each run creates a fresh line and fresh users, then tears everything down.

Usage:
  python bench.py speech.wav
  python bench.py speech.wav --runs 20
  python bench.py speech.wav --server http://host:5000
"""
import argparse
import asyncio
import statistics
import sys
import time
import uuid
import numpy as np
import requests
from livekit import rtc

DEFAULT_SERVER    = "http://localhost:4001"
DEFAULT_RUNS      = 10
AGENT_WAIT_S      = 20    # max seconds to wait for bridge agent to appear
RUN_TIMEOUT_S     = 15    # max seconds to wait for first TTS frame per run
FRAME_DURATION_S  = 0.02  # 20ms audio frames


# ---------------------------------------------------------------------------
# Single isolated run
# ---------------------------------------------------------------------------

class BenchRun:
    """One benchmark run: fresh line, fresh users, single measurement."""

    def __init__(self, server_url: str, wav_data: np.ndarray, sample_rate: int):
        self.server_url  = server_url
        self.wav_data    = wav_data
        self.sample_rate = sample_rate

        self.user_a_id   = f"bench_a_{uuid.uuid4().hex[:6]}"
        self.user_b_id   = f"bench_b_{uuid.uuid4().hex[:6]}"
        self.line_id     = None
        self.livekit_url = None

        self.home_room: rtc.Room         = None  # User A — home room
        self.line_room: rtc.Room         = None  # User B — line room
        self.audio_source: rtc.AudioSource = None

        self._first_frame_event = asyncio.Event()
        self._first_frame_time: float   = None
        self._measuring         = False   # only capture frames while actively measuring

    async def setup(self):
        # 1. Create a fresh line (User A is the creator)
        r = requests.post(
            f"{self.server_url}/api/lines/create",
            json={"user_id": self.user_a_id},
        )
        r.raise_for_status()
        self.line_id = r.json()["line_id"]

        # 2. Connect User A — gets home room token + line token
        r = requests.post(
            f"{self.server_url}/api/users/connect",
            json={
                "user_id": self.user_a_id,
                "line_id": self.line_id,
                "connection_state": "connected",
            },
        )
        r.raise_for_status()
        a = r.json()
        self.livekit_url = a["livekit_url"]

        # 3. Connect User B — joins same line, gets their own line token
        r = requests.post(
            f"{self.server_url}/api/users/connect",
            json={
                "user_id": self.user_b_id,
                "line_id": self.line_id,
                "connection_state": "connected",
            },
        )
        r.raise_for_status()
        b = r.json()

        # 4. User A joins their home room and publishes mic track
        self.home_room = rtc.Room()
        await self.home_room.connect(self.livekit_url, a["token"])

        self.audio_source = rtc.AudioSource(self.sample_rate, 1)
        mic = rtc.LocalAudioTrack.create_audio_track("mic", self.audio_source)
        opts = rtc.TrackPublishOptions()
        opts.source = rtc.TrackSource.SOURCE_MICROPHONE
        await self.home_room.local_participant.publish_track(mic, opts)

        # 5. User B joins the line room and listens for TTS audio
        self.line_room = rtc.Room()
        self.line_room.on("track_subscribed", self._on_track_subscribed)
        await self.line_room.connect(self.livekit_url, b["line_token"])

        # Subscribe to User A's agent tracks already present when we connect
        for participant in self.line_room.remote_participants.values():
            if self.user_a_id not in participant.identity:
                continue
            for pub in participant.track_publications.values():
                if pub.kind == rtc.TrackKind.KIND_AUDIO and pub.track:
                    asyncio.ensure_future(self._drain_audio(pub.track))

        # 6. Wait for User A's bridge agent to appear in the home room
        await self._wait_for_agent()

    def _on_track_subscribed(
        self,
        track: rtc.Track,
        publication: rtc.RemoteTrackPublication,
        participant: rtc.RemoteParticipant,
    ):
        if track.kind != rtc.TrackKind.KIND_AUDIO:
            return
        # Only measure audio from User A's agent (works for both direct :line
        # and LiveKit Cloud participant-forwarding :home identities)
        if self.user_a_id not in participant.identity:
            return
        asyncio.ensure_future(self._drain_audio(track))

    async def _drain_audio(self, track: rtc.AudioTrack):
        """Consume audio; signal on the first non-silent frame received while measuring."""
        stream = rtc.AudioStream(track)
        async for event in stream:
            if self._measuring and not self._first_frame_event.is_set():
                # Ignore silence frames — the agent track sends these continuously
                # even before TTS starts (WebRTC keepalive). Only trigger on real audio.
                if np.any(np.frombuffer(bytes(event.frame.data), dtype=np.int16)):
                    self._first_frame_time = time.perf_counter()
                    self._first_frame_event.set()

    async def _wait_for_agent(self):
        agent_identity = f"agent:{self.user_a_id}:home"
        deadline = time.monotonic() + AGENT_WAIT_S
        while time.monotonic() < deadline:
            for p in self.home_room.remote_participants.values():
                if p.identity == agent_identity:
                    return
            await asyncio.sleep(0.3)
        raise TimeoutError(
            f"Bridge agent '{agent_identity}' did not appear within {AGENT_WAIT_S}s"
        )

    async def measure(self) -> float | None:
        """Inject WAV into User A's mic. Return latency ms, or None on timeout."""
        samples_per_frame = int(self.sample_rate * FRAME_DURATION_S)
        t_start = None

        for i in range(0, len(self.wav_data), samples_per_frame):
            chunk = self.wav_data[i : i + samples_per_frame]
            if len(chunk) < samples_per_frame:
                chunk = np.pad(chunk, (0, samples_per_frame - len(chunk)))

            frame = rtc.AudioFrame(
                data=chunk.tobytes(),
                sample_rate=self.sample_rate,
                num_channels=1,
                samples_per_channel=len(chunk),
            )
            # Start the clock and open the gate on the very first frame sent
            if t_start is None:
                t_start = time.perf_counter()
                self._measuring = True

            await self.audio_source.capture_frame(frame)
            await asyncio.sleep(FRAME_DURATION_S)

        try:
            await asyncio.wait_for(self._first_frame_event.wait(), timeout=RUN_TIMEOUT_S)
        except asyncio.TimeoutError:
            return None

        return (self._first_frame_time - t_start) * 1000

    async def teardown(self):
        if self.home_room:
            await self.home_room.disconnect()
        if self.line_room:
            await self.line_room.disconnect()


# ---------------------------------------------------------------------------
# Benchmark runner
# ---------------------------------------------------------------------------

class Benchmark:
    def __init__(self, server_url: str, wav_path: str, runs: int):
        self.server_url = server_url
        self.wav_path   = wav_path
        self.runs       = runs
        self.results: list[float] = []
        self.failures   = 0

    def _load_audio(self) -> tuple[np.ndarray, int]:
        try:
            import miniaudio
        except ImportError:
            print("❌  miniaudio is required: pipenv install miniaudio")
            sys.exit(1)

        try:
            decoded = miniaudio.decode_file(self.wav_path, output_format=miniaudio.SampleFormat.SIGNED16, nchannels=1)
        except Exception as e:
            print(f"❌  Failed to decode audio file: {e}")
            sys.exit(1)

        sample_rate = decoded.sample_rate
        wav_data = np.frombuffer(bytes(decoded.samples), dtype=np.int16)

        duration = len(wav_data) / sample_rate
        print(f"   Audio:  {self.wav_path}  ({duration:.1f}s, {sample_rate}Hz mono)")
        return wav_data, sample_rate

    async def run_all(self):
        wav_data, sample_rate = self._load_audio()
        print(f"   Runs:   {self.runs}\n")

        for i in range(self.runs):
            run = BenchRun(self.server_url, wav_data, sample_rate)
            ms = None
            try:
                await run.setup()
                ms = await run.measure()
            except Exception as e:
                print(f"  Run {i + 1:>2}: ERROR — {e}")
                self.failures += 1
            finally:
                await run.teardown()

            if ms is None and self.failures == i + 1:
                # Already counted above
                pass
            elif ms is None:
                print(f"  Run {i + 1:>2}: TIMEOUT")
                self.failures += 1
            else:
                icon = "✅" if ms < 700 else ("⚠️ " if ms < 1000 else "❌")
                print(f"  Run {i + 1:>2}: {ms:>6.0f}ms  {icon}")
                self.results.append(ms)

        self._print_summary()

    def _print_summary(self):
        w = 46
        print(f"\n{'═' * w}")
        print(f"  📊  Benchmark Summary")
        print(f"{'═' * w}")
        print(f"  Runs:    {len(self.results)} succeeded,  {self.failures} failed / timed out")

        if not self.results:
            print("  No successful runs — check server logs.")
            print(f"{'═' * w}\n")
            return

        s = sorted(self.results)
        n = len(s)

        def pct(p: int) -> float:
            return s[min(int(n * p / 100), n - 1)]

        def grade(ms: float) -> str:
            return "✅" if ms < 700 else ("⚠️ " if ms < 1000 else "❌")

        avg = statistics.mean(s)
        p50 = pct(50)
        p95 = pct(95)
        p99 = pct(99)

        print(f"  avg:     {avg:>6.0f}ms  {grade(avg)}")
        print(f"  p50:     {p50:>6.0f}ms  {grade(p50)}")
        print(f"  p95:     {p95:>6.0f}ms  {grade(p95)}")
        print(f"  p99:     {p99:>6.0f}ms  {grade(p99)}")
        print(f"  min/max: {s[0]:.0f}ms / {s[-1]:.0f}ms")
        print(f"{'─' * w}")
        verdict = "p95 under 700ms target ✅" if p95 < 700 else "p95 over 700ms target ❌"
        print(f"  {verdict}")
        print(f"{'═' * w}\n")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

async def main(args):
    print("\n🏁  Alterline E2E Latency Benchmark")
    print(f"   Server: {args.server}")
    bench = Benchmark(args.server, args.wav, args.runs)
    await bench.run_all()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Alterline end-to-end latency benchmark",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python bench.py speech.wav
  python bench.py speech.wav --runs 20
  python bench.py speech.wav --server http://my-server:5000
        """,
    )
    parser.add_argument("wav", help="Audio file containing speech (WAV or MP3)")
    parser.add_argument("--server", default=DEFAULT_SERVER, help="Alterline server URL")
    parser.add_argument("--runs", type=int, default=DEFAULT_RUNS, help="Number of runs (default: 10)")
    args = parser.parse_args()

    asyncio.run(main(args))
