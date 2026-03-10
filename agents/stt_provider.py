"""
Abstract base class for Speech-to-Text (STT) providers.

Implement this interface to plug in a new STT backend without modifying
the bridge agent logic.
"""
from abc import ABC, abstractmethod
from typing import Optional

from livekit import rtc


class STTProvider(ABC):
    """
    Provider-agnostic interface for streaming speech recognition.

    Implementations must be able to:
    - Accept raw audio frames and buffer/process them
    - Return transcript data (partial or final) when available
    - Manage the underlying provider connection lifecycle
    """

    @property
    @abstractmethod
    def is_connected(self) -> bool:
        """Return True if the underlying provider connection is active."""
        ...

    @abstractmethod
    async def start(self) -> None:
        """Open the provider connection and start accepting audio."""
        ...

    @abstractmethod
    async def recognize(self, audio_frame: rtc.AudioFrame) -> Optional[dict]:
        """
        Feed an audio frame to the provider and return a transcript if one is
        ready, or None if more audio is needed.

        The returned dict (when not None) must contain at minimum:
            text        (str)   — the recognised text
            is_final    (bool)  — True for a complete utterance, False for a partial
            stt_done_at (float) — time.time() when the transcript was produced

        Optional keys (for latency tracking):
            utterance_id    (str)
            speech_start_at (float)
        """
        ...

    @abstractmethod
    async def stop(self) -> None:
        """Disconnect from the provider and release all resources."""
        ...

    def drain(self) -> None:
        """
        Discard any buffered (un-consumed) transcripts.

        Called by the bridge agent after it finishes broadcasting, to flush
        any transcripts that captured echo audio.  The default implementation
        is a no-op; override if your provider buffers results internally.
        """
