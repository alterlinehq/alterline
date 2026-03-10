"""
Abstract base classes for Text-to-Speech (TTS) providers.

Implement ``TTSProvider`` to plug in a new TTS backend, and optionally
implement ``TTSStreamingSession`` to support low-latency streaming of
partial transcripts.
"""
from abc import ABC, abstractmethod
from typing import Optional, Iterator

import numpy as np


class TTSStreamingSession(ABC):
    """
    A single streaming TTS utterance.

    The session receives incremental text pushes and streams audio to the
    configured destinations in real-time.  One session corresponds to one
    spoken utterance.

    Typical lifecycle::

        session = tts_provider.create_streaming_session(destinations, loop, ...)
        await session.start()

        # For each partial transcript received from STT:
        ok = await session.push(partial_text, ...)

        # When the final transcript arrives:
        ok = await session.finalize(final_text, ...)

        # To abort (e.g. on conflict or cancellation):
        await session.cancel()
    """

    @abstractmethod
    async def start(self) -> None:
        """Initialize the streaming context (e.g. open a WebSocket context)."""
        ...

    @abstractmethod
    async def push(self, text: str, utterance_id: Optional[str] = None,
                   speech_start_at: Optional[float] = None) -> bool:
        """
        Append new words to the in-progress synthesis.

        Args:
            text: The *full* accumulated transcript so far (not just the delta).
            utterance_id: Correlation ID for latency tracking.
            speech_start_at: Timestamp of first detected speech (for latency).

        Returns:
            True on success, False on conflict (the new text doesn't extend
            what was already sent — caller should cancel this session).
        """
        ...

    @abstractmethod
    async def finalize(self, text: str, stt_done_at: Optional[float] = None) -> bool:
        """
        Close the synthesis stream with the final utterance text.

        Blocks until all audio has been produced and sent to the destinations.

        Returns:
            True on success, False on conflict.
        """
        ...

    @abstractmethod
    async def cancel(self) -> None:
        """Abort this session best-effort (e.g. when the user restarts)."""
        ...


class TTSProvider(ABC):
    """
    Provider-agnostic interface for text-to-speech synthesis.

    All implementations must support:
    - Batch synthesis via ``synthesize()``
    - Streaming synthesis via ``synthesize_stream()``
    - Connection lifecycle via ``start()`` / ``stop()``

    Optionally, providers can support *streaming sessions* (low-latency
    synthesis that begins before the final transcript is known) by overriding
    ``supports_streaming`` and ``create_streaming_session()``.
    """

    @property
    @abstractmethod
    def sample_rate(self) -> int:
        """Output PCM sample rate in Hz (e.g. 48 000)."""
        ...

    @abstractmethod
    def start(self) -> None:
        """Open any persistent connections (e.g. a WebSocket to the provider)."""
        ...

    @abstractmethod
    def stop(self) -> None:
        """Close all connections and release resources."""
        ...

    @abstractmethod
    def synthesize_stream(self, text: str,
                          timing: Optional[dict] = None) -> Iterator[np.ndarray]:
        """
        Synthesize *text* and yield int16 PCM chunks as they arrive.

        Args:
            text: Text to synthesize.
            timing: Optional dict that, if provided, will be populated in-place
                by the implementation with latency-related timestamps and
                derived metrics for observability.

                Implementations MAY add provider-specific keys, but should
                populate the following standard keys when the information is
                available so that bridge logic can consume them consistently:

                - ``send_start_ts``: float UNIX timestamp (seconds) when the
                  synthesis request was sent to the provider.
                - ``first_chunk_ts``: float UNIX timestamp (seconds) when the
                  first audio chunk was received from the provider.
                - ``send_to_first_chunk_s``: float latency in seconds between
                  ``send_start_ts`` and ``first_chunk_ts``.
                - ``complete_ts`` (optional): float UNIX timestamp (seconds)
                  when the final audio chunk was received.
                - ``send_to_complete_s`` (optional): float latency in seconds
                  between ``send_start_ts`` and ``complete_ts``.

                Implementations MUST handle the case where ``timing`` is None
                by not attempting to write timing information.

        Yields:
            numpy.ndarray of dtype int16 containing raw PCM samples.
        """
        ...

    def synthesize(self, text: str) -> np.ndarray:
        """
        Synthesize *text* and return the complete audio as a float32 array.

        The default implementation concatenates all chunks from
        ``synthesize_stream()``.  Override for a more efficient one-shot path.
        """
        chunks = list(self.synthesize_stream(text))
        if not chunks:
            return np.zeros(int(self.sample_rate * 0.5), dtype=np.float32)
        audio = np.concatenate(chunks)
        return audio.astype(np.float32) / 32767.0

    def reconnect(self) -> None:
        """
        Re-establish the provider connection after a transient error.

        The default implementation calls ``stop()`` then ``start()``.
        Override for a more efficient strategy.
        """
        self.stop()
        self.start()

    @property
    def supports_streaming(self) -> bool:
        """
        Return True if this provider supports ``TTSStreamingSession``.

        When True, ``create_streaming_session()`` will return a session object
        rather than None.  The bridge agent uses this to decide whether to
        start TTS on partial transcripts.
        """
        return False

    def create_streaming_session(self, destinations: list,
                                 loop, user_id: str = None,
                                 line_id: str = None) -> Optional[TTSStreamingSession]:
        """
        Create a new streaming TTS session for one utterance.

        Args:
            destinations: List of ``(AudioSource, name)`` tuples to push audio to.
            loop: The asyncio event loop.
            user_id: User ID (for latency tracking/logging).
            line_id: Line ID (for latency tracking/logging).

        Returns:
            A ``TTSStreamingSession`` instance, or None if streaming is not
            supported by this provider.
        """
        return None
