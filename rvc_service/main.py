"""
RVC Sidecar Service

Loads all voice models at startup and exposes a single POST /convert endpoint.
Uses direct pipeline invocation (bypasses rvc_python's file-based API) to
eliminate file I/O and librosa overhead from the hot path.

Environment variables:
  RVC_VOICES_DIR   Path to voices directory (default: "voices")
  RVC_DEVICE       Inference device: "cpu", "cuda", "mps" (default: "cpu")
  RVC_F0_METHOD    Pitch extraction method: "pm", "rmvpe" (default: "rmvpe")

Usage:
  uvicorn main:app --host 0.0.0.0 --port 8001
"""
import asyncio
import logging
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from time import perf_counter
from typing import Dict, Optional

# Limit torch/BLAS thread count before any heavy imports — prevents threading-related
# segfaults in fairseq on macOS (must happen before torch is imported by rvc_python)
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("VECLIB_MAXIMUM_THREADS", "1")

import numpy as np
import torch
from concurrent.futures import ThreadPoolExecutor
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import Response

logging.basicConfig(level=logging.INFO, format="%(levelname)s:%(name)s:%(message)s")
logger = logging.getLogger(__name__)

# Single-worker executor: serialises all inference calls so they never compete
# for the GPU. Concurrent requests queue here rather than thrashing.
_infer_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="rvc_infer")

models: dict = {}  # voice_name -> RVCInference

SESSION_IDLE_TIMEOUT = 60.0  # seconds before an idle session is evicted
NOISE_FLOOR = float(os.environ.get("RVC_NOISE_FLOOR", "40.0"))  # RMS below which audio is treated as silence
WINDOW_MS = int(os.environ.get("RVC_WINDOW_MS", "1200"))
HOP_MS    = int(os.environ.get("RVC_HOP_MS",    "500"))

sessions: Dict[str, "StreamingRVCSession"] = {}


class StreamingRVCSession:
    """
    Maintains per-session rolling buffer and sliding-window inference state.

    Window / hop sizes are fixed at construction time:
      window_ms  – how much audio the model sees per inference call (≈1200ms)
      hop_ms     – how much new audio advances the window and is returned (≈300ms)

    On each push():
      • Append incoming audio to the buffer.
      • When buffer >= window_samples: run inference on the last window_samples,
        return the trailing hop_samples of output, and retain the preceding
        (window - hop) samples as overlap for the next call.
    """

    def __init__(
        self,
        rvc,
        voice_name: str,
        pitch_shift: int = 0,
        window_ms: int = 1200,
        hop_ms: int = 500,
        sr: int = 16000,
    ):
        self.rvc = rvc
        self.voice_name = voice_name
        self.pitch_shift = pitch_shift
        self._sr = sr
        self.window_samples = int(window_ms / 1000 * sr)  # 19200
        self.hop_samples = int(hop_ms / 1000 * sr)        # 4800
        self.buffer: np.ndarray = np.zeros(0, dtype=np.int16)
        self.lock = asyncio.Lock()
        self.last_active: float = time.monotonic()
        self._chunk_count: int = 0
        self._waiters: int = 0  # requests waiting to acquire lock

    def append(self, audio_in: np.ndarray) -> None:
        """Append normalized audio to the rolling buffer. Call while holding lock."""
        self.last_active = time.monotonic()
        self.buffer = np.concatenate((self.buffer, audio_in))

    def has_window(self) -> bool:
        return len(self.buffer) >= self.window_samples

    def extract_window(self) -> np.ndarray:
        """Return the most recent window_samples. Call while holding lock."""
        return self.buffer[-self.window_samples:]

    def advance(self) -> None:
        """
        Slide the buffer forward by hop_samples.
        Retains (window_samples - hop_samples) of overlap for the next call.
        Call after a successful inference while still holding lock.
        """
        overlap = self.window_samples - self.hop_samples
        self.buffer = self.buffer[-overlap:]
        self._chunk_count += 1


async def _session_cleanup_loop() -> None:
    """Background task: evict sessions idle longer than SESSION_IDLE_TIMEOUT."""
    while True:
        await asyncio.sleep(10)
        now = time.monotonic()
        expired = [
            sid for sid, s in list(sessions.items())
            if now - s.last_active > SESSION_IDLE_TIMEOUT
        ]
        for sid in expired:
            sessions.pop(sid, None)
            logger.info(f"Session '{sid}' evicted (idle >{SESSION_IDLE_TIMEOUT:.0f}s)")


async def _gpu_keepwarm_loop() -> None:
    """Background task: run a dummy inference every 5s to keep GPU clocks high.
    Prevents power-state transitions that cause latency spikes on the first
    inference after a silence period."""
    dummy = np.zeros(WINDOW_MS * 16, dtype=np.int16)  # WINDOW_MS ms of silence
    loop = asyncio.get_running_loop()
    while True:
        await asyncio.sleep(5)
        if not models:
            continue
        rvc = next(iter(models.values()))
        try:
            await loop.run_in_executor(_infer_executor, _infer_direct, rvc, dummy, 0)
        except Exception:
            pass  # keep-warm is best-effort


def _infer_direct(rvc, audio_int16: np.ndarray, pitch_shift: int) -> np.ndarray:
    """
    Run voice conversion directly via rvc.vc.pipeline(), bypassing all file I/O.

    The old path: write WAV → vc_single (librosa.load) → write WAV → read WAV
    added ~140ms of fixed Python overhead per call. This function calls the
    underlying pipeline with a numpy array, eliminating that overhead.

    Args:
        rvc:         RVCInference instance (model already loaded)
        audio_int16: int16 PCM at 16kHz
        pitch_shift: semitones to shift pitch

    Returns:
        int16 PCM at 16kHz
    """
    rvc.f0up_key = pitch_shift
    model_info = rvc.models[rvc.current_model]
    file_index = model_info.get("index") or ""

    if getattr(rvc.vc, "hubert_model", None) is None:
        raise RuntimeError("HuBERT model not loaded — warmup failed at startup")

    # vc_single normalises with librosa (float32, roughly [-1, 1]).
    # Replicate that here: int16 → float32 → gentle clip to 0.95 peak.
    audio = audio_int16.astype(np.float32) / 32768.0
    audio_max = np.abs(audio).max() / 0.95
    if audio_max > 1.0:
        audio /= audio_max

    t0 = perf_counter()

    with torch.inference_mode():
        audio_opt = rvc.vc.pipeline.pipeline(
            rvc.vc.hubert_model,
            rvc.vc.net_g,
            0,              # speaker id
            audio,
            "stream",       # input_audio_path — dummy (not read from disk)
            [0, 0, 0],      # times — profiling array (mutated in-place, not read from disk)
            rvc.f0up_key,
            rvc.f0method,
            file_index,
            rvc.index_rate,
            rvc.vc.if_f0,
            rvc.filter_radius,
            rvc.vc.tgt_sr,
            rvc.resample_sr,
            rvc.rms_mix_rate,
            rvc.vc.version,
            rvc.protect,
            None,           # f0_file (optional)
        )

    # pipeline() returns CPU data (numpy/int16), so GPU ops are already implicitly
    # synced by the time we're here. An explicit synchronize() would trigger a
    # CUDA interrupt storm (r=247 run-queue spikes observed in vmstat) that stalls
    # the inference thread. Skip it — timing accuracy is acceptable without it.
    elapsed_ms = (perf_counter() - t0) * 1000

    logger.info(
        f"pipeline_direct: {elapsed_ms:.1f}ms  f0method={rvc.f0method}  "
        f"device={rvc.device}  out_samples={len(audio_opt)}"
    )

    # pipeline() returns int16 at tgt_sr (it normalises internally).
    # Resample to 16kHz if the model uses a different output rate.
    out_sr = rvc.vc.tgt_sr
    if out_sr != 16000:
        from scipy.signal import resample_poly
        import math
        g = math.gcd(16000, out_sr)
        # resample_poly needs float input; values stay in int16 scale after resample
        audio_float = audio_opt.astype(np.float32)
        audio_float = resample_poly(audio_float, 16000 // g, out_sr // g)
        result = np.clip(audio_float, -32768, 32767).astype(np.int16)
    else:
        result = np.clip(audio_opt, -32768, 32767).astype(np.int16)

    return result


def _load_all_models():
    from rvc_python.infer import RVCInference

    voices_dir = Path(os.environ.get("RVC_VOICES_DIR", "voices"))
    device = os.environ.get("RVC_DEVICE", "cpu")

    # rvc_python's Config singleton ignores the device argument — device_config()
    # always auto-detects hardware and overwrites it. On Apple Silicon it calls
    # torch.backends.mps.is_available() and forces MPS. Patching that function
    # before the singleton is created is the only reliable way to enforce CPU.
    if device == "cpu":
        torch.backends.mps.is_available = lambda: False

    if not voices_dir.is_dir():
        logger.warning(f"Voices directory '{voices_dir}' not found — no voices loaded")
        return

    for voice_dir in sorted(voices_dir.iterdir()):
        if not voice_dir.is_dir():
            continue
        pth_files = list(voice_dir.glob("*.pth"))
        if not pth_files:
            continue

        index_files = list(voice_dir.glob("*.index"))
        index_path = str(index_files[0]) if index_files else ""

        try:
            f0_method = os.environ.get("RVC_F0_METHOD", "rmvpe")
            rvc = RVCInference(device=device)
            rvc.load_model(str(pth_files[0]), index_path=index_path)
            # MUST be set AFTER load_model() — load_model resets f0method to
            # the model's stored default ("pm"), silently discarding any value
            # assigned before the call.
            rvc.f0method = f0_method
            logger.info(f"RVC f0_method: {rvc.f0method}")

            # Warmup: use vc_single (file-based) once to trigger lazy HuBERT
            # loading and CUDA kernel compilation. After this, _infer_direct
            # can call pipeline() directly without the file overhead.
            logger.info(f"Warming up '{voice_dir.name}' (loading HuBERT)...")
            import tempfile, wave as _wave
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as fin:
                warmup_in = fin.name
            warmup_out = warmup_in.replace(".wav", "_warmup.wav")
            try:
                with _wave.open(warmup_in, "w") as wf:
                    wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(16000)
                    wf.writeframes(np.zeros(16000, dtype=np.int16).tobytes())
                from scipy.io import wavfile as _wavfile
                rvc.f0up_key = 0
                model_info = rvc.models[rvc.current_model]
                wav_opt = rvc.vc.vc_single(
                    sid=0, input_audio_path=warmup_in,
                    f0_up_key=0, f0_method=rvc.f0method,
                    file_index=model_info.get("index") or "", file_index2="",
                    index_rate=rvc.index_rate, filter_radius=rvc.filter_radius,
                    resample_sr=rvc.resample_sr, rms_mix_rate=rvc.rms_mix_rate,
                    protect=rvc.protect, f0_file=None,
                )
                if not isinstance(wav_opt, tuple):
                    _wavfile.write(warmup_out, rvc.vc.tgt_sr, wav_opt)
                logger.info(f"Warmup complete for '{voice_dir.name}'")
            except Exception as warmup_err:
                logger.warning(f"Warmup failed for '{voice_dir.name}' (non-fatal): {warmup_err}")
            finally:
                import os as _os
                for p in (warmup_in, warmup_out):
                    if _os.path.exists(p): _os.unlink(p)

            # Only register the voice if HuBERT loaded successfully.
            # A failed warmup leaves hubert_model=None; inference would then
            # raise RuntimeError and silently return zeros on every request.
            if getattr(rvc.vc, 'hubert_model', None) is None:
                logger.error(
                    f"HuBERT not loaded for '{voice_dir.name}' after warmup — "
                    f"voice will NOT be registered (requests would return silence)."
                )
            else:
                models[voice_dir.name] = rvc
                logger.info(f"Loaded voice '{voice_dir.name}' on {device}")
        except Exception as e:
            logger.error(f"Failed to load voice '{voice_dir.name}': {e}", exc_info=True)


@asynccontextmanager
async def lifespan(app: FastAPI):
    _load_all_models()
    logger.info(f"RVC service ready — {len(models)} voice(s): {list(models)}  window={WINDOW_MS}ms  hop={HOP_MS}ms  noise_floor={NOISE_FLOOR}")
    cleanup_task = asyncio.create_task(_session_cleanup_loop())
    keepwarm_task = asyncio.create_task(_gpu_keepwarm_loop())
    yield
    cleanup_task.cancel()
    keepwarm_task.cancel()
    models.clear()
    sessions.clear()


app = FastAPI(lifespan=lifespan)


@app.get("/health")
def health():
    return {"status": "ok", "voices": list(models.keys()), "window_ms": WINDOW_MS, "hop_ms": HOP_MS, "noise_floor": NOISE_FLOOR}


def _normalize_audio(audio_in: np.ndarray) -> np.ndarray:
    """Normalize int16 PCM to a fixed target RMS for consistent model input."""
    TARGET_RMS = 3277.0
    in_rms = float(np.sqrt(np.mean(audio_in.astype(np.float32) ** 2)))
    if in_rms > NOISE_FLOOR:
        gain = TARGET_RMS / in_rms
        audio_in = np.clip(audio_in.astype(np.float32) * gain, -32768, 32767).astype(np.int16)
    return audio_in, in_rms


def _normalize_output(result: np.ndarray) -> np.ndarray:
    """Normalize output RMS to prevent loudness jumps from model gain variation."""
    TARGET_RMS = 3277.0
    out_rms = float(np.sqrt(np.mean(result.astype(np.float32) ** 2)))
    if out_rms > NOISE_FLOOR:
        gain = TARGET_RMS / out_rms
        result = np.clip(result.astype(np.float32) * gain, -32768, 32767).astype(np.int16)
    return result, out_rms


@app.post("/convert")
async def convert(
    request: Request,
    voice: str = Query(...),
    pitch_shift: int = Query(0),
    session_id: Optional[str] = Query(None),
):
    """
    Convert voice audio.

    Request body: raw int16 PCM at 16kHz
    Response body: raw int16 PCM at 16kHz  (empty body = still buffering)

    Without session_id: stateless — full inference on the supplied audio.
    With session_id:    stateful  — sliding-window inference across calls.
      • First call(s) return an empty body while the window fills.
      • Once window_samples have accumulated, each call returns hop_samples
        of converted audio and retains the overlap for the next call.
    """
    if voice not in models:
        raise HTTPException(
            status_code=404,
            detail=f"Voice '{voice}' not loaded. Available: {list(models.keys())}",
        )

    body = await request.body()
    if not body:
        raise HTTPException(status_code=400, detail="Empty audio body")

    if len(body) % 2 != 0:
        logger.warning(f"Body has odd byte count ({len(body)}) — trimming 1 byte")
        body = body[:-1]

    audio_in = np.frombuffer(body, dtype=np.int16)
    audio_in, in_rms = _normalize_audio(audio_in)

    logger.info(
        f"convert: in={len(audio_in)} samples ({len(audio_in)/16000*1000:.0f}ms) "
        f"rms_in={in_rms:.1f}"
        + (f"  session={session_id}" if session_id else "")
    )

    loop = asyncio.get_running_loop()

    # ── Stateful (session) path ──────────────────────────────────────────────
    if session_id is not None:
        if session_id not in sessions:
            sessions[session_id] = StreamingRVCSession(
                rvc=models[voice],
                voice_name=voice,
                pitch_shift=pitch_shift,
                window_ms=WINDOW_MS,
                hop_ms=HOP_MS,
            )
        session = sessions[session_id]

        if session.voice_name != voice:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Session '{session_id}' was created for voice "
                    f"'{session.voice_name}', cannot switch to '{voice}'."
                ),
            )

        # Track requests waiting for the lock. If N > 0 when we acquire,
        # our audio is stale — skip inference to let the latest request run.
        session._waiters += 1
        lock_acquired = False
        try:
            async with session.lock:
                lock_acquired = True
                session._waiters -= 1
                session.append(audio_in)

                if not session.has_window():
                    # Still accumulating — return empty body to signal "buffering"
                    logger.debug(
                        f"session={session_id} buffering: "
                        f"{len(session.buffer)}/{session.window_samples} samples"
                    )
                    return Response(b"", media_type="application/octet-stream")

                # If more requests are queued behind us, our audio is already
                # stale. Advance the window and drain without hitting the GPU —
                # the last waiter will run inference on the freshest audio.
                if session._waiters > 0:
                    session.advance()
                    logger.debug(
                        f"session={session_id} backlog drain "
                        f"({session._waiters} still waiting)"
                    )
                    return Response(b"", media_type="application/octet-stream")

                # Skip GPU inference entirely for silent chunks. The emitter will
                # fill the gap with silence. This prevents the model from
                # processing (and distorting) near-zero-RMS input, and keeps
                # the GPU free for real speech.
                if in_rms <= NOISE_FLOOR:
                    session.advance()
                    logger.debug(
                        f"session={session_id} silence skip (rms_in={in_rms:.1f})"
                    )
                    return Response(b"", media_type="application/octet-stream")

                window = session.extract_window()
                try:
                    result = await loop.run_in_executor(
                        _infer_executor, _infer_direct, session.rvc, window, session.pitch_shift
                    )
                except asyncio.CancelledError:
                    # Client disconnected while inference was running.
                    # advance() so the next request doesn't re-process this window.
                    session.advance()
                    raise
                session.advance()
        finally:
            # Cancelled while waiting for the lock (never acquired) — undo increment.
            if not lock_acquired:
                session._waiters = max(0, session._waiters - 1)

        # Return only the trailing hop_samples so output rate equals input rate
        hop = session.hop_samples
        if len(result) > hop:
            result = result[-hop:]

        result, out_rms = _normalize_output(result)
        logger.info(
            f"session={session_id} chunk=#{session._chunk_count} "
            f"out={len(result)} samples rms_out={out_rms:.1f}"
        )
        return Response(result.tobytes(), media_type="application/octet-stream")

    # ── Stateless path (legacy) ──────────────────────────────────────────────
    result = await loop.run_in_executor(
        _infer_executor, _infer_direct, models[voice], audio_in, pitch_shift
    )

    result, out_rms = _normalize_output(result)
    logger.info(f"convert: out={len(result)} samples rms_out={out_rms:.1f}")
    return Response(result.tobytes(), media_type="application/octet-stream")


@app.post("/end_session")
async def end_session(session_id: str = Query(...)):
    """
    Terminate a streaming session and free its buffer.
    Safe to call even if the session has already expired.
    """
    removed = sessions.pop(session_id, None)
    if removed is None:
        raise HTTPException(
            status_code=404,
            detail=f"Session '{session_id}' not found (already ended or never created).",
        )
    logger.info(f"Session '{session_id}' ended by client after {removed._chunk_count} chunks")
    return {"status": "ok", "session_id": session_id, "chunks_processed": removed._chunk_count}
