"""
RVC (Retrieval-based Voice Conversion) pipeline — HTTP sidecar mode.

Buffers incoming 16kHz int16 audio and forwards chunks to the rvc_service
sidecar for inference.

Latency budget:
  chunk_ms accumulation + inference + network + upsample ≈ total latency.

  With rvc_python on RTX 4090 the HuBERT feature extraction dominates at
  ~250-300ms per call regardless of f0 method or chunk size.  chunk_ms must
  be ≥ inference_ms for stable real-time output; 500ms gives ~20% headroom.

  Total end-to-end latency (Fly → RunPod): ~500ms inference + ~150ms network
  ≈ 650ms.  Acceptable for identity conversion; reduce by co-locating
  bridge agent and RVC service in the same region.
"""
import logging
import uuid
import numpy as np
import requests
from time import perf_counter
from typing import Optional
from collections import deque

logger = logging.getLogger(__name__)


class RVCVoicePipeline:
    """
    Real-time voice conversion via HTTP sidecar.

    Buffers incoming 16kHz int16 audio; once chunk_ms of new samples arrive,
    prepends context_ms of prior audio and POSTs the full window to the
    rvc_service. Returns only the trailing chunk_ms of output.
    """

    def __init__(
        self,
        http_url: str,
        voice_name: str,
        pitch_shift: int = 0,
        chunk_ms: int = 500,
        context_ms: int = 30,
    ):
        """
        Args:
            http_url:    Base URL of the rvc_service, e.g. "http://localhost:8001"
            voice_name:  Voice name to request (subfolder name under voices/)
            pitch_shift: Semitones to shift pitch (0 = no shift)
            chunk_ms:    New audio per inference call in ms (default 500).
                         Should equal the server-side hop_ms so input and output
                         rates match.  The server accumulates a full window
                         (≈1500ms) before returning output; first few calls will
                         receive an empty response body (still buffering).
            context_ms:  Prior audio prepended for pitch continuity in stateless
                         mode (default 30). Unused in session (stateful) mode.
        """
        self._http_url = http_url.rstrip("/")
        self._voice_name = voice_name
        self.pitch_shift = pitch_shift

        self._sr = 16000
        self.chunk_samples = int(chunk_ms / 1000 * self._sr)
        self.context_samples = int(context_ms / 1000 * self._sr)

        self._input_buf: np.ndarray = np.empty(0, dtype=np.int16)
        self._context_buf: np.ndarray = np.zeros(self.context_samples, dtype=np.int16)

        # Each pipeline instance owns one server-side session.
        self._session_id: str = str(uuid.uuid4())

        self._chunk_count = 0
        self._rolling_latencies: deque = deque(maxlen=50)
        self._session = requests.Session()

    def load(self):
        """
        Verify the sidecar is reachable and the requested voice is available.
        Raises RuntimeError on failure.
        """
        try:
            resp = self._session.get(f"{self._http_url}/health", timeout=10.0)
            resp.raise_for_status()
            data = resp.json()
            available = data.get("voices", [])
            if self._voice_name and self._voice_name not in available:
                raise RuntimeError(
                    f"Voice '{self._voice_name}' not available in RVC service. "
                    f"Available: {available}"
                )
            logger.info(
                f"RVC service healthy at {self._http_url} "
                f"— voice '{self._voice_name}' ready"
            )
        except RuntimeError:
            raise
        except Exception as e:
            raise RuntimeError(
                f"RVC service unreachable at {self._http_url}: {e}"
            ) from e

    def push(self, audio_16k: np.ndarray) -> Optional[np.ndarray]:
        """
        Append audio to the input buffer. Returns int16 at 16kHz when a
        chunk is ready, None if still buffering.
        """
        self._input_buf = np.concatenate((self._input_buf, audio_16k))

        if len(self._input_buf) >= self.chunk_samples:
            chunk = self._input_buf[:self.chunk_samples]
            self._input_buf = self._input_buf[self.chunk_samples:]
            return self._run_inference(chunk)

        return None

    def flush(self) -> Optional[np.ndarray]:
        """Process remaining buffer (call on stream end)."""
        if len(self._input_buf) == 0:
            return None
        chunk = self._input_buf.copy()
        self._input_buf = np.empty(0, dtype=np.int16)
        return self._run_inference(chunk)

    def reset(self):
        """
        Clear local buffers and rotate to a new server-side session.

        Call on silence→speech transitions or agent stop.  The old session is
        ended on the server (best-effort) so its buffer memory is released
        promptly rather than waiting for the idle-timeout eviction.
        """
        self.end_session()
        self._session_id = str(uuid.uuid4())
        self._input_buf = np.empty(0, dtype=np.int16)
        self._context_buf = np.zeros(self.context_samples, dtype=np.int16)
        self._chunk_count = 0
        self._rolling_latencies.clear()
        logger.debug(f"RVC pipeline reset — new session_id={self._session_id}")

    def end_session(self):
        """
        Notify the sidecar to release the current session buffer.
        Best-effort: errors are logged but not re-raised.
        """
        try:
            self._session.post(
                f"{self._http_url}/end_session",
                params={"session_id": self._session_id},
                timeout=5.0,
            )
        except Exception as e:
            logger.debug(f"end_session (non-fatal): {e}")

    def convert(self, audio_16k: np.ndarray) -> np.ndarray:
        """
        Convert a complete utterance in one shot (turn-based mode).
        No chunking, no context overlap — just POST the whole utterance
        and return the converted audio at 16kHz int16.
        Returns silence on error.
        """
        try:
            t0 = perf_counter()
            resp = self._session.post(
                f"{self._http_url}/convert",
                params={"voice": self._voice_name, "pitch_shift": self.pitch_shift},
                data=audio_16k.tobytes(),
                headers={"Content-Type": "application/octet-stream"},
                timeout=30.0,
            )
            resp.raise_for_status()
            elapsed_ms = (perf_counter() - t0) * 1000
            audio_out = np.frombuffer(resp.content, dtype=np.int16).copy()
            self._rolling_latencies.append(elapsed_ms)
            avg = sum(self._rolling_latencies) / len(self._rolling_latencies)
            logger.info(
                f"rvc_convert: {elapsed_ms:.1f}ms  avg={avg:.1f}ms  "
                f"in_samples={len(audio_16k)}  out_samples={len(audio_out)}"
            )
            return audio_out
        except Exception as e:
            logger.error(f"RVC convert error (returning silence): {e}", exc_info=True)
            return np.zeros(len(audio_16k), dtype=np.int16)

    def _run_inference(self, new_chunk: np.ndarray) -> Optional[np.ndarray]:
        """
        POST new_chunk to the sidecar with session_id for stateful sliding-window
        inference.  The server accumulates audio until its window fills (≈1200ms),
        then returns hop_samples (≈300ms) of converted audio per call.

        Returns:
            np.ndarray of int16 PCM when the server produces output.
            None when the server signals it is still buffering (empty response).
            Silence array on HTTP/inference errors.
        """
        from requests.exceptions import ReadTimeout, ConnectionError as ReqConnectionError

        try:
            t0 = perf_counter()
            resp = self._session.post(
                f"{self._http_url}/convert",
                params={
                    "voice": self._voice_name,
                    "pitch_shift": self.pitch_shift,
                    "session_id": self._session_id,
                },
                data=new_chunk.tobytes(),
                headers={"Content-Type": "application/octet-stream"},
                timeout=30.0,
            )
            resp.raise_for_status()
            elapsed_ms = (perf_counter() - t0) * 1000

            if not resp.content:
                # Server is still filling its window — normal during warm-up
                logger.debug(
                    f"rvc_infer: buffering ({elapsed_ms:.0f}ms)  "
                    f"session={self._session_id}"
                )
                return None

            audio_out = np.frombuffer(resp.content, dtype=np.int16).copy()

            self._chunk_count += 1
            self._rolling_latencies.append(elapsed_ms)
            avg = sum(self._rolling_latencies) / len(self._rolling_latencies)
            logger.info(
                f"rvc_infer #{self._chunk_count}: {elapsed_ms:.1f}ms  "
                f"avg={avg:.1f}ms  out_samples={len(audio_out)}  "
                f"session={self._session_id}"
            )

            return audio_out

        except (ReadTimeout, ReqConnectionError) as e:
            # The server's executor thread is still running — we can't cancel it.
            # Reset the session so subsequent requests go to a fresh session and
            # the stuck thread eventually drains without blocking future inference.
            elapsed_ms = (perf_counter() - t0) * 1000
            logger.warning(
                f"RVC inference timeout after {elapsed_ms:.0f}ms — "
                f"resetting session {self._session_id}: {e}"
            )
            self.reset()  # end_session() + new session_id
            return None

        except Exception as e:
            if isinstance(e, requests.exceptions.HTTPError) and \
                    e.response is not None and e.response.status_code == 404:
                # Server restarted or model not yet loaded — transient.
                # Return None (buffering) so the emitter plays silence and the
                # chunk sender moves on. When the server is healthy again, the
                # next request auto-creates a fresh session and resumes output.
                logger.warning(
                    f"RVC 404 (server restart / model loading?) — "
                    f"holding session {self._session_id}: {e}"
                )
                return None
            logger.error(f"RVC HTTP inference error (returning silence): {e}", exc_info=True)
            return np.zeros(self.chunk_samples, dtype=np.int16)
