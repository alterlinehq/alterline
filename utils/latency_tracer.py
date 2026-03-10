"""
Latency tracer for measuring end-to-end pipeline latency per utterance.

Events tracked:
  speech_start          - First partial transcript received (user started speaking)
  stt_complete          - Final/forced transcript ready from STT
  tts_start             - TTS synthesis started (Cartesia request sent)
  tts_first_frame_sent  - First 20ms audio frame published to LiveKit source
  audio_received_client - Client reports first audio frame received (optional)

Metrics computed per utterance:
  stt_latency_ms   = stt_complete - speech_start
  tts_ttfb_ms      = tts_first_frame_sent - tts_start
  e2e_server_ms    = tts_first_frame_sent - speech_start  (primary metric)
  e2e_full_ms      = audio_received_client - speech_start (if client reports)

Target: e2e_server_ms < 700ms
"""
import logging
import threading
import time
import uuid
from collections import deque
from typing import Any, Optional, Dict

logger = logging.getLogger(__name__)


class LatencyTrace:
    """Timing record for a single utterance broadcast."""

    def __init__(self, utterance_id: str, user_id: str = None, line_id: str = None):
        self.utterance_id = utterance_id
        self.user_id = user_id
        self.line_id = line_id
        self.events: Dict[str, float] = {}

    def mark(self, event: str, ts: float = None):
        self.events[event] = ts if ts is not None else time.time()

    def compute(self) -> dict:
        e = self.events
        out: dict = {'utterance_id': self.utterance_id, 'user_id': self.user_id, 'line_id': self.line_id}

        if 'speech_start' in e and 'stt_complete' in e:
            out['stt_latency_ms'] = round((e['stt_complete'] - e['speech_start']) * 1000)
        if 'tts_start' in e and 'tts_first_frame_sent' in e:
            out['tts_ttfb_ms'] = round((e['tts_first_frame_sent'] - e['tts_start']) * 1000)
        if 'speech_start' in e and 'tts_first_frame_sent' in e:
            out['e2e_server_ms'] = round((e['tts_first_frame_sent'] - e['speech_start']) * 1000)
        if 'speech_start' in e and 'audio_received_client' in e:
            out['e2e_full_ms'] = round((e['audio_received_client'] - e['speech_start']) * 1000)

        return out


def _compute_stats(completed: list) -> dict:
    """Shared stat computation over a list of completed trace dicts."""
    if not completed:
        return {'count': 0}

    result: dict = {'count': len(completed)}
    for metric in ('stt_latency_ms', 'tts_ttfb_ms', 'e2e_server_ms', 'e2e_full_ms'):
        values = sorted(t[metric] for t in completed if metric in t)
        if values:
            n = len(values)
            result[metric] = {
                'count': n,
                'avg': round(sum(values) / n),
                'p50': values[n // 2],
                'p95': values[min(int(n * 0.95), n - 1)],
                'p99': values[min(int(n * 0.99), n - 1)],
                'min': values[0],
                'max': values[-1],
            }
    return result


class LatencyTracer:
    """
    Thread-safe tracer for concurrent utterances across multiple users.
    Keeps the last `max_history` completed utterances for stat computation.
    """

    def __init__(self, max_history: int = 500):
        self._traces: Dict[str, LatencyTrace] = {}
        self._completed: deque = deque(maxlen=max_history)
        self._lock = threading.Lock()

    def start(self, utterance_id: str = None, user_id: str = None, line_id: str = None) -> str:
        """Create a new trace. Returns the utterance_id (generated if not provided)."""
        uid = utterance_id or str(uuid.uuid4())
        with self._lock:
            self._traces[uid] = LatencyTrace(uid, user_id, line_id)
        return uid

    def mark(self, utterance_id: str, event: str, ts: float = None):
        """Record a timestamp for an event. No-op if utterance_id is unknown."""
        with self._lock:
            trace = self._traces.get(utterance_id)
        if trace:
            trace.mark(event, ts)

    def complete(self, utterance_id: str) -> Optional[dict]:
        """
        Finalize a trace, compute metrics, move to completed history.
        Returns the computed metrics dict, or None if utterance not found.
        """
        with self._lock:
            trace = self._traces.pop(utterance_id, None)
            if trace:
                result = trace.compute()
                self._completed.append(result)
                return result
        return None

    def recent(self, n: int = 20) -> list:
        """Return the last n completed utterance reports."""
        with self._lock:
            return list(self._completed)[-n:]

    def stats(self) -> dict:
        """Compute aggregate p50/p95/p99 over all completed traces."""
        with self._lock:
            completed = list(self._completed)
        return _compute_stats(completed)

    def stats_for_user(self, user_id: str) -> dict:
        """Compute aggregate stats for a single user's utterances."""
        with self._lock:
            completed = [t for t in self._completed if t.get('user_id') == user_id]
        return _compute_stats(completed)

    def stats_for_line(self, line_id: str) -> dict:
        """Compute aggregate stats across all users in a line room."""
        with self._lock:
            completed = [t for t in self._completed if t.get('line_id') == line_id]
        return _compute_stats(completed)


# Global singleton — imported by bridge_agent and app
tracer = LatencyTracer()


def log_latency_report(report: Dict[str, Any]) -> None:
    """Pretty-print a completed utterance latency report."""
    uid = report.get('utterance_id', '?')[:8]
    lines = [f"📊 Latency [{uid}] user={report.get('user_id', '?')}:"]
    if 'stt_latency_ms' in report:
        lines.append(f"   STT:        {report['stt_latency_ms']}ms")
    if 'tts_ttfb_ms' in report:
        lines.append(f"   TTS TTFB:   {report['tts_ttfb_ms']}ms")
    if 'e2e_server_ms' in report:
        e2e = report['e2e_server_ms']
        icon = "✅" if e2e < 700 else ("⚠️" if e2e < 1000 else "❌")
        lines.append(f"   E2E server: {e2e}ms {icon}")
    if 'e2e_full_ms' in report:
        lines.append(f"   E2E full:   {report['e2e_full_ms']}ms")
    logger.info("\n".join(lines))
