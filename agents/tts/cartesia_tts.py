"""
Cartesia implementation of the TTSProvider interface.

Uses the Cartesia Sonic 3 API for text-to-speech synthesis with support
for low-latency streaming via a persistent WebSocket connection.
"""
import asyncio
import logging
import threading
import time
from collections import deque
from typing import Iterator, Optional

import numpy as np
from cartesia import Cartesia
from livekit import rtc

from agents.tts_provider import TTSProvider, TTSStreamingSession
from utils.latency_tracer import tracer as latency_tracer, log_latency_report
from utils.text_utils import normalize_words

logger = logging.getLogger(__name__)


class CartesiaStreamingTTSSession(TTSStreamingSession):
    """
    Streaming TTS session for Cartesia.

    Manages one streaming TTS utterance — accepts incremental text pushes and
    streams audio to LiveKit in real-time via a persistent Cartesia WebSocket
    context.
    """

    def __init__(self, tts: 'CartesiaSpeechSynthesizer', destinations: list,
                 loop: asyncio.AbstractEventLoop,
                 user_id: str = None, line_id: str = None):
        self._tts = tts
        self._destinations = destinations
        self._loop = loop
        self._user_id = user_id
        self._line_id = line_id
        self._ctx = None
        self._sent_text: str = ""
        self._chunk_queue: asyncio.Queue = asyncio.Queue()
        self._consumer_task: Optional[asyncio.Task] = None
        self._receive_started: bool = False
        self._cancelled: bool = False
        self._done_event: asyncio.Event = asyncio.Event()
        self.ws_send_at: Optional[float] = None
        self.ws_first_chunk_at: Optional[float] = None
        # Latency tracking fields
        self._utterance_id: Optional[str] = None
        self._speech_start_at: Optional[float] = None
        self._stt_done_at: Optional[float] = None
        self._tts_start: Optional[float] = None

    async def start(self) -> None:
        """Create Cartesia WebSocket context and start consumer task."""
        voice = {"mode": "id", "id": self._tts.voice_id}
        self._ctx = self._tts._ws_conn.context(
            model_id=self._tts.model_id,
            voice=voice,
            output_format=self._tts._output_format,
        )
        self._consumer_task = asyncio.ensure_future(self._consume_audio())

    def _compute_diff(self, new_text: str) -> Optional[str]:
        """
        Compute the new words to append to what was already sent.
        Returns None on conflict (new doesn't extend sent), '' if no new words,
        or the new suffix string.
        """
        sent_words = normalize_words(self._sent_text)
        new_norm = normalize_words(new_text)

        # Check that new_text starts with exactly what we already sent
        if sent_words and new_norm[:len(sent_words)] != sent_words:
            return None  # conflict — new transcript doesn't extend prior text

        n_new = len(new_norm) - len(sent_words)
        if n_new <= 0:
            return ""  # no new words

        # Use original (non-normalized) words for the suffix so punctuation is preserved
        orig_words = new_text.split()
        if len(orig_words) >= n_new:
            return " ".join(orig_words[-n_new:])
        return ""

    async def push(self, text: str, utterance_id: Optional[str] = None,
                   speech_start_at: Optional[float] = None) -> bool:
        """
        Push incremental text to Cartesia with continue_=True.
        Returns False on conflict (caller should cancel), True otherwise.
        """
        diff = self._compute_diff(text)
        if diff is None:
            return False  # conflict
        if not diff:
            return True  # no new words yet

        # Record timing on first push
        if self.ws_send_at is None:
            self.ws_send_at = time.time()
            self._tts_start = self.ws_send_at

        if utterance_id and not self._utterance_id:
            self._utterance_id = utterance_id
        if speech_start_at and not self._speech_start_at:
            self._speech_start_at = speech_start_at

        voice = {"mode": "id", "id": self._tts.voice_id}
        ctx = self._ctx
        model_id = self._tts.model_id
        output_format = self._tts._output_format
        diff_text = diff  # capture for lambda

        await self._loop.run_in_executor(
            None,
            lambda: ctx.send(
                model_id=model_id,
                transcript=diff_text,
                voice=voice,
                output_format=output_format,
                continue_=True,
            )
        )

        self._sent_text = text

        # Start receive thread on first send
        if not self._receive_started:
            self._receive_started = True
            t = threading.Thread(target=self._receive_chunks, daemon=True)
            t.start()

        return True

    async def finalize(self, text: str, stt_done_at: Optional[float] = None) -> bool:
        """
        Finalize the utterance with the complete text. Returns False on conflict.
        Blocks until all audio has been consumed and sent to LiveKit.
        """
        if stt_done_at:
            self._stt_done_at = stt_done_at

        diff = self._compute_diff(text)
        if diff is None:
            return False  # conflict

        voice = {"mode": "id", "id": self._tts.voice_id}
        ctx = self._ctx
        model_id = self._tts.model_id
        output_format = self._tts._output_format

        if diff:
            diff_text = diff
            await self._loop.run_in_executor(
                None,
                lambda: ctx.send(
                    model_id=model_id,
                    transcript=diff_text,
                    voice=voice,
                    output_format=output_format,
                    continue_=False,
                )
            )
        else:
            # No new text — signal end of input
            await self._loop.run_in_executor(None, ctx.no_more_inputs)

        self._sent_text = text

        # If receive thread never started (utterance < 4 words → skipped push()),
        # start it now so we can drain the response
        if not self._receive_started:
            self._receive_started = True
            t = threading.Thread(target=self._receive_chunks, daemon=True)
            t.start()

        # Block until the consumer task drains all audio
        await self._done_event.wait()
        return True

    async def cancel(self) -> None:
        """Cancel this streaming session best-effort."""
        self._cancelled = True
        ctx = self._ctx
        if ctx:
            try:
                await self._loop.run_in_executor(None, ctx.cancel)
            except Exception:
                pass
        if self._consumer_task and not self._consumer_task.done():
            self._consumer_task.cancel()
        self._done_event.set()

    def _receive_chunks(self):
        """Background thread: receive audio chunks from Cartesia and enqueue them."""
        def _enqueue(coro):
            """Schedule a coroutine on the event loop from this thread, ignoring loop-closed errors."""
            if self._loop.is_closed():
                return
            try:
                asyncio.run_coroutine_threadsafe(coro, self._loop)
            except RuntimeError:
                pass  # loop closed between the check and the call — harmless

        try:
            for response in self._ctx.receive():
                if self._cancelled or self._loop.is_closed():
                    break
                if response.type == "done":
                    break
                if response.type == "error":
                    logger.error(f"Cartesia streaming error response: {response}")
                    # Reconnect WebSocket so the next utterance isn't affected
                    try:
                        self._tts.reconnect()
                        logger.info("Cartesia WebSocket reconnected after error")
                    except Exception as _re:
                        logger.warning(f"Cartesia WebSocket reconnect failed: {_re}")
                    break
                if response.type == "chunk" and response.audio:
                    if self.ws_first_chunk_at is None:
                        self.ws_first_chunk_at = time.time()
                    chunk = np.frombuffer(response.audio, dtype=np.int16)
                    _enqueue(self._chunk_queue.put(chunk))
        except Exception as e:
            if not self._cancelled:
                logger.error(f"Error in streaming TTS receive thread: {e}")
        finally:
            # Always put sentinel so consumer can exit
            _enqueue(self._chunk_queue.put(None))

    async def _consume_audio(self):
        """Consume audio chunks from the queue and push 20ms frames to LiveKit sources."""
        samples_per_frame = int(self._tts.sample_rate * 0.02)  # 20ms frames
        buf_deque = deque()
        buf_len = 0
        total_samples = 0
        first_frame_sent = False
        tts_first_frame: Optional[float] = None

        try:
            while True:
                chunk = await self._chunk_queue.get()
                if chunk is None:
                    break

                buf_deque.append(chunk)
                buf_len += len(chunk)

                # Send complete 20ms frames as they become available
                while buf_len >= samples_per_frame:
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
                        sample_rate=self._tts.sample_rate,
                        num_channels=1,
                        samples_per_channel=len(frame_data),
                    )
                    for source, _ in self._destinations:
                        await source.capture_frame(frame)

                    if not first_frame_sent:
                        first_frame_sent = True
                        tts_first_frame = time.time()
                        if self.ws_send_at and self.ws_first_chunk_at:
                            cartesia_ms = (self.ws_first_chunk_at - self.ws_send_at) * 1000
                            logger.info(f"⏱️  Streaming TTS Cartesia TTFB: {cartesia_ms:.0f}ms")

            # Drain partial tail frame (zero-pad to samples_per_frame)
            if buf_len > 0:
                remaining_buf = np.concatenate(list(buf_deque))
                padded = np.zeros(samples_per_frame, dtype=np.int16)
                padded[:len(remaining_buf)] = remaining_buf
                frame = rtc.AudioFrame(
                    data=padded.tobytes(),
                    sample_rate=self._tts.sample_rate,
                    num_channels=1,
                    samples_per_channel=len(padded),
                )
                for source, _ in self._destinations:
                    await source.capture_frame(frame)
                total_samples += len(remaining_buf)

            duration = total_samples / self._tts.sample_rate
            dest_names = ", ".join(name for _, name in self._destinations)
            logger.info(f"  ✅ Streaming TTS: streamed {duration:.2f}s of audio to {dest_names}")

        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error(f"Error in streaming TTS consumer: {e}", exc_info=True)
        finally:
            # Full latency report — all timestamps available now that audio is complete
            if self._utterance_id and tts_first_frame:
                latency_tracer.start(self._utterance_id,
                                     user_id=self._user_id, line_id=self._line_id)
                if self._speech_start_at:
                    latency_tracer.mark(self._utterance_id, 'speech_start', self._speech_start_at)
                if self._stt_done_at:
                    latency_tracer.mark(self._utterance_id, 'stt_complete', self._stt_done_at)
                if self._tts_start:
                    latency_tracer.mark(self._utterance_id, 'tts_start', self._tts_start)
                latency_tracer.mark(self._utterance_id, 'tts_first_frame_sent', tts_first_frame)
                report = latency_tracer.complete(self._utterance_id)
                if report:
                    log_latency_report(report)
            self._done_event.set()


class CartesiaSpeechSynthesizer(TTSProvider):
    """
    Text-to-speech using Cartesia Sonic 3 API.
    """

    def __init__(self, api_key: str, voice_id: str = "a0e99841-438c-4a64-b679-ae501e7d6091",
                 sample_rate: int = 48000):
        """
        Initialize Cartesia TTS.

        Args:
            api_key: Cartesia API key
            voice_id: Cartesia voice ID (default is Sonic 3 voice)
            sample_rate: Output sample rate
        """
        if not api_key:
            raise ValueError("Cartesia API key is required")

        self.client = Cartesia(api_key=api_key)
        self.voice_id = voice_id
        self._sample_rate = sample_rate
        self.model_id = "sonic-3"

        self._output_format = {
            "container": "raw",
            "encoding": "pcm_s16le",
            "sample_rate": self._sample_rate,
        }

        self._ws_conn = None

        logger.info(f"Cartesia TTS initialized with voice_id: {voice_id}, model: {self.model_id}")

    # ------------------------------------------------------------------
    # TTSProvider interface
    # ------------------------------------------------------------------

    @property
    def sample_rate(self) -> int:
        return self._sample_rate

    def start(self) -> None:
        """Open a persistent WebSocket connection to Cartesia (avoids per-call HTTP overhead)."""
        try:
            manager = self.client.tts.websocket_connect()
            self._ws_conn = manager.enter()
            logger.info("Cartesia WebSocket connected")
        except Exception as e:
            logger.warning(f"Cartesia WebSocket connect failed, falling back to SSE: {e}")
            self._ws_conn = None

    def stop(self) -> None:
        """Close the persistent WebSocket connection."""
        conn = self._ws_conn
        self._ws_conn = None
        if conn:
            try:
                conn.close()
            except Exception:
                pass

    def reconnect(self) -> None:
        """Close and reopen the WebSocket connection (called after a streaming error)."""
        old = self._ws_conn
        self._ws_conn = None
        if old:
            try:
                old.close()
            except Exception:
                pass
        self.start()

    def synthesize_stream(self, text: str,
                          timing: Optional[dict] = None) -> Iterator[np.ndarray]:
        """
        Synthesize speech from text, yielding int16 PCM chunks as they arrive.
        Uses WebSocket (persistent connection) when available, SSE as fallback.

        timing: optional dict; on WebSocket path, populated with:
          'ws_send_at'        — time.time() immediately before ctx.send()
          'ws_first_chunk_at' — time.time() immediately after first chunk received

        Yields:
            np.ndarray: int16 PCM audio chunks
        """
        if self._ws_conn is not None:
            yield from self._synthesize_ws(text, timing)
        else:
            yield from self._synthesize_sse(text)

    @property
    def supports_streaming(self) -> bool:
        """Return True when a persistent WebSocket connection is open."""
        return self._ws_conn is not None

    def create_streaming_session(self, destinations: list, loop,
                                 user_id: str = None,
                                 line_id: str = None) -> Optional[CartesiaStreamingTTSSession]:
        """
        Create a Cartesia streaming TTS session for one utterance.

        Returns None if no WebSocket connection is available (streaming not
        supported in SSE-fallback mode).
        """
        if not self._ws_conn:
            return None
        return CartesiaStreamingTTSSession(self, destinations, loop,
                                           user_id=user_id, line_id=line_id)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _synthesize_ws(self, text: str, timing: Optional[dict] = None) -> Iterator[np.ndarray]:
        voice = {"mode": "id", "id": self.voice_id}
        try:
            ctx = self._ws_conn.context(
                model_id=self.model_id,
                voice=voice,
                output_format=self._output_format,
            )
            if timing is not None:
                timing['ws_send_at'] = time.time()
            ctx.send(
                model_id=self.model_id,
                transcript=text,
                voice=voice,
                output_format=self._output_format,
                continue_=False,
            )
            first = True
            for response in ctx.receive():
                if response.type == "chunk" and response.audio:
                    if first and timing is not None:
                        timing['ws_first_chunk_at'] = time.time()
                        first = False
                    yield np.frombuffer(response.audio, dtype=np.int16)
        except Exception as e:
            logger.error(f"Error in Cartesia TTS (WebSocket): {e}")

    def _synthesize_sse(self, text: str) -> Iterator[np.ndarray]:
        import base64
        try:
            for chunk in self.client.tts.generate_sse(
                model_id=self.model_id,
                transcript=text,
                voice={"id": self.voice_id},
                output_format=self._output_format,
            ):
                if hasattr(chunk, 'data') and chunk.data:
                    yield np.frombuffer(base64.b64decode(chunk.data), dtype=np.int16)
        except Exception as e:
            logger.error(f"Error in Cartesia TTS (SSE): {e}")
