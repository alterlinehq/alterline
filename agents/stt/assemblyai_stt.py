"""
AssemblyAI implementation of the STTProvider interface.

Uses the AssemblyAI Streaming v3 API for real-time speech recognition.
"""
import asyncio
import logging
import os
import time
import uuid
from typing import Optional

import numpy as np
from livekit import rtc
from assemblyai.streaming.v3 import (
    StreamingClient,
    StreamingClientOptions,
    StreamingParameters,
    StreamingEvents,
)

from agents.stt_provider import STTProvider

logger = logging.getLogger(__name__)


class AssemblyAISpeechRecognizer(STTProvider):
    """
    Real-time speech recognition using AssemblyAI's streaming v3 API.
    """

    def __init__(self, api_key: str, sample_rate: int = 16000):
        """
        Initialize AssemblyAI speech recognizer.

        Args:
            api_key: AssemblyAI API key
            sample_rate: Audio sample rate (AssemblyAI expects 16kHz)
        """
        if not api_key:
            raise ValueError("AssemblyAI API key is required")

        self.api_key = api_key
        self.sample_rate = sample_rate
        self.transcript_queue = asyncio.Queue()
        self.client = None
        self.last_transcript = None  # Track last transcript to prevent duplicates
        self.min_confidence = float(os.environ.get('STT_MIN_CONFIDENCE', '0.00'))

        # Per-utterance latency tracking (reset on each new utterance)
        self._utterance_id: Optional[str] = None   # current utterance correlation ID
        self._speech_start_at: Optional[float] = None  # timestamp of first partial

        # Audio buffering - AssemblyAI requires 50-1000ms chunks
        self.audio_buffer = bytearray()
        self.min_chunk_bytes = int(sample_rate * 0.1 * 2)  # 100ms of 16-bit audio
        self._frame_count = 0

        # Pre-allocated buffer for resampling (avoids per-frame allocations)
        # Sized for a typical 48kHz→16kHz downsample of a 960-sample frame (48kHz @ 20ms)
        self._resample_factor = 0
        self._resample_out = None

        logger.info(f"AssemblyAI STT initialized with sample rate: {sample_rate}Hz (v3 API)")

    # ------------------------------------------------------------------
    # STTProvider interface
    # ------------------------------------------------------------------

    @property
    def is_connected(self) -> bool:
        """Return True if the AssemblyAI streaming client is active."""
        return self.client is not None

    async def start(self) -> None:
        """Start the transcriber connection"""
        try:
            # Create streaming client with v3 API
            options = StreamingClientOptions(
                sample_rate=self.sample_rate,
                api_key=self.api_key,
            )

            self.client = StreamingClient(options=options)

            # Set up event handlers using StreamingEvents enum
            self.client.on(StreamingEvents.Begin, self._on_begin)
            self.client.on(StreamingEvents.Turn, self._on_turn)
            self.client.on(StreamingEvents.Error, self._on_error)

            # Connect with parameters
            params = StreamingParameters(
                sample_rate=self.sample_rate,
                encoding='pcm_s16le',
                format_turns=True,  # Format transcripts as turns
            )
            self.client.connect(params)

            logger.info("AssemblyAI transcriber connected (v3 API)")
        except Exception as e:
            logger.error(f"Failed to connect AssemblyAI transcriber: {e}")
            raise

    async def recognize(self, audio_frame: rtc.AudioFrame) -> Optional[dict]:
        """
        Process audio frame for speech recognition.
        Returns transcript data when available, None otherwise.

        Args:
            audio_frame: Audio frame from LiveKit (48kHz by default)
        """
        if not self.client:
            logger.warning("AssemblyAI client not started")
            return None

        # Convert audio to bytes
        audio_data = audio_frame.data

        # AssemblyAI expects 16kHz, so we need to resample from 48kHz if necessary
        if audio_frame.sample_rate != self.sample_rate:
            factor = audio_frame.sample_rate // self.sample_rate
            audio_np = np.frombuffer(audio_data, dtype=np.int16)
            out_len = len(audio_np) // factor

            # Reuse output buffer if size matches, otherwise allocate once
            if self._resample_factor != factor or self._resample_out is None or len(self._resample_out) != out_len:
                self._resample_factor = factor
                self._resample_out = np.empty(out_len, dtype=np.int16)

            self._resample_out[:] = audio_np[::factor]
            audio_data = self._resample_out.tobytes()

        # Add to buffer
        self.audio_buffer.extend(audio_data)

        # Send audio to AssemblyAI when we have enough (100ms chunks)
        if len(self.audio_buffer) >= self.min_chunk_bytes:
            try:
                chunk = bytes(self.audio_buffer[:self.min_chunk_bytes])
                # Run synchronous WebSocket write in executor to avoid blocking the event loop
                loop = asyncio.get_event_loop()
                await loop.run_in_executor(None, self.client.stream, chunk)

                # Remove sent data from buffer
                self.audio_buffer = self.audio_buffer[self.min_chunk_bytes:]

                # Debug: log every 100 chunks sent
                self._frame_count += 1
                if self._frame_count % 100 == 0:
                    chunk_duration_ms = (len(chunk) / 2 / self.sample_rate) * 1000
                    logger.debug(f"Sent {self._frame_count} chunks to AssemblyAI ({len(chunk)} bytes, {chunk_duration_ms:.1f}ms)")
            except Exception as e:
                logger.error(f"Error streaming audio to AssemblyAI: {e}")

        # Check if we have any transcripts available
        try:
            transcript_data = self.transcript_queue.get_nowait()
            logger.debug(f"Retrieved transcript from queue: {transcript_data}")
            return transcript_data
        except asyncio.QueueEmpty:
            return None

    async def stop(self) -> None:
        """Stop the transcriber connection"""
        if not self.client:
            return
        client = self.client
        self.client = None  # prevent further use immediately
        try:
            loop = asyncio.get_event_loop()
            await asyncio.wait_for(
                loop.run_in_executor(None, lambda: client.disconnect(terminate=True)),
                timeout=5.0,
            )
            logger.info("AssemblyAI transcriber disconnected")
        except asyncio.TimeoutError:
            logger.warning("AssemblyAI transcriber disconnect timed out — forcing stop event")
            # Unblock the SDK's background threads so they can exit cleanly
            if hasattr(client, '_stop_event'):
                client._stop_event.set()
            if hasattr(client, '_websocket') and client._websocket:
                try:
                    client._websocket.close()
                except Exception:
                    pass
        except Exception as e:
            logger.error(f"Error closing AssemblyAI transcriber: {e}")

    def drain(self) -> None:
        """Discard all buffered (unconsumed) transcripts from the queue."""
        while not self.transcript_queue.empty():
            try:
                self.transcript_queue.get_nowait()
                logger.debug("🗑️  Discarded buffered transcript (likely echo)")
            except asyncio.QueueEmpty:
                break

    # ------------------------------------------------------------------
    # Internal callbacks
    # ------------------------------------------------------------------

    def _on_turn(self, client, event):
        """Callback when a turn (transcript) is received"""
        logger.debug("STT (AssemblyAI) - Turn event received")

        # Process both partial and complete transcripts for lower latency
        if hasattr(event, 'transcript') and event.transcript:
            if hasattr(event, 'end_of_turn') and event.end_of_turn:
                # Check if this is a formatted turn
                is_formatted = hasattr(event, 'turn_is_formatted') and event.turn_is_formatted

                if is_formatted:
                    # Filter out very short or low-confidence transcripts to prevent fragmentation
                    transcript = event.transcript.strip()
                    confidence = getattr(event, 'end_of_turn_confidence', 0.0)

                    # Skip if too short (likely a fragment) or low confidence
                    if len(transcript) <= 3 or confidence < self.min_confidence:
                        logger.debug(f"STT (AssemblyAI) - Skipping short/low-confidence (conf: {confidence:.3f}, min: {self.min_confidence})")
                        return

                    # This is the final, formatted transcript
                    logger.info(f"STT (AssemblyAI) - User speaking (conf: {confidence:.3f})")
                    stt_done_at = time.time()
                    self.transcript_queue.put_nowait({
                        'text': transcript,
                        'is_final': True,
                        'stt_done_at': stt_done_at,
                        'utterance_id': self._utterance_id,
                        'speech_start_at': self._speech_start_at,
                    })
                    self.last_transcript = transcript

                    # Reset utterance state — sentence complete
                    self._utterance_id = None
                    self._speech_start_at = None
                else:
                    logger.debug("STT (AssemblyAI) - Unformatted turn (skipping)")
            else:
                # Partial transcript — accumulating, not broadcasting yet.
                # We wait for a formatted end_of_turn (sentence boundary with punctuation).
                current_time = time.time()
                transcript = event.transcript.strip()

                if len(transcript) > 10:
                    if self._speech_start_at is None:
                        # First partial — record speech start for latency tracking
                        self._utterance_id = str(uuid.uuid4())
                        self._speech_start_at = current_time

                    logger.debug("STT (AssemblyAI) - User speaking (accumulating)")
                    self.transcript_queue.put_nowait({
                        'text': transcript,
                        'is_final': False,
                        'stt_done_at': current_time,
                        'utterance_id': self._utterance_id,
                        'speech_start_at': self._speech_start_at,
                    })

    def _on_begin(self, client, event):
        """Callback when session begins"""
        logger.info(f"AssemblyAI session started: {event.id}")

    def _on_error(self, client, error):
        """Callback when an error occurs"""
        logger.error(f"AssemblyAI STT error: {error}")
