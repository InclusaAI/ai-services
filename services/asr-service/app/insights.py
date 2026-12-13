"""In-memory presenter-coaching telemetry, keyed by session.

Speaks the ``GET /v1/sessions/{sessionId}/insights`` contract. Transcription
(REST and WebSocket) feeds word timestamps and confidences in; the snapshot
endpoint derives speaking pace, clarity and an engagement heuristic from a
sliding time window. Real engagement/vision signals can be fused in later — the
store deliberately keeps the math tiny and dependency-free so it can run on the
same process as the ASR server without another hop.

State is process-local by design (a dev/staging scaffold). A multi-replica
deployment should back this with Redis/Kafka; the API shape stays identical.
"""

from __future__ import annotations

import re
import threading
from collections import defaultdict, deque

from inclusaai_contracts.api import InsightSnapshot, PaceStatus
from inclusaai_utils import now_ms

_WORD_RE = re.compile(r"[A-Za-z0-9']+")

#: Speaking-rate band considered optimal for presentations (words per minute).
OPTIMAL_WPM_LOW = 130
OPTIMAL_WPM_HIGH = 160


class InsightStore:
    """Sliding-window word/clarity samples for any number of sessions."""

    def __init__(self, window_ms: int = 60_000) -> None:
        self.window_ms = window_ms
        self._words: dict[str, deque[tuple[int, int]]] = defaultdict(deque)
        self._confidence: dict[str, deque[float]] = defaultdict(deque)
        self._last_speech: dict[str, int] = {}
        self._lock = threading.Lock()

    # ---------------------------------------------------------------- ingestion
    def record_transcript(
        self,
        session_id: str,
        text: str,
        *,
        timestamp_ms: int | None = None,
        confidence: float | None = None,
        duration_ms: int = 1000,
    ) -> None:
        """Fold one transcript fragment into a session's telemetry window."""
        words = _WORD_RE.findall(text)
        at = timestamp_ms if timestamp_ms is not None else now_ms()
        with self._lock:
            bucket = self._words[session_id]
            bucket.append((at, len(words)))
            while bucket and at - bucket[0][0] > self.window_ms:
                bucket.popleft()
            if confidence is not None:
                conf = self._confidence[session_id]
                conf.append(float(confidence))
                while len(conf) > 1000:
                    conf.popleft()
            if words:
                self._last_speech[session_id] = at + duration_ms

    # ------------------------------------------------------------------ snapshot
    def snapshot(self, session_id: str, *, now: int | None = None) -> InsightSnapshot:
        """Compute the current telemetry snapshot for ``session_id``."""
        current = now if now is not None else now_ms()
        with self._lock:
            samples = [
                (t, count)
                for t, count in self._words.get(session_id, ())
                if current - t <= self.window_ms
            ]
            confidences = list(self._confidence.get(session_id, ()))
            last_speech = self._last_speech.get(session_id)

        # Measure the window actually covered by samples; a brand-new session
        # falls back to a full window so a single chunk isn't reported as 60k wpm.
        span_ms = self.window_ms if not samples else max(1000, current - min(t for t, _ in samples))
        word_count = sum(count for _, count in samples)
        elapsed_minutes = min(span_ms, self.window_ms) / 60_000
        wpm = int(round(word_count / elapsed_minutes)) if elapsed_minutes > 0 else 0

        clarity = (
            sum(confidences) / len(confidences)
            if confidences
            else (0.7 if word_count else 0.0)
        )
        clarity = round(min(1.0, max(0.0, clarity)), 3)

        center = (OPTIMAL_WPM_LOW + OPTIMAL_WPM_HIGH) / 2
        half_band = (OPTIMAL_WPM_HIGH - OPTIMAL_WPM_LOW) / 2
        pace_quality = max(0.0, 1.0 - abs(wpm - center) / (half_band * 4))
        speaking_now = last_speech is not None and current - last_speech < 10_000
        engagement = round(
            min(1.0, 0.45 + 0.30 * pace_quality + (0.20 if speaking_now else 0.0)), 3
        )

        if not word_count:
            pace, recommendation = PaceStatus.SLOW, "Waiting for speech samples..."
        elif wpm < OPTIMAL_WPM_LOW:
            pace = PaceStatus.SLOW
            recommendation = "Try a slightly faster pace to keep the audience engaged."
        elif wpm > OPTIMAL_WPM_HIGH:
            pace = PaceStatus.FAST
            recommendation = "Slow down a little — your pace is above the optimal range."
        else:
            pace = PaceStatus.OPTIMAL
            recommendation = "Speaking pace is optimal — keep it up."

        return InsightSnapshot(
            session_id=session_id,
            timestamp_ms=current,
            wpm=wpm,
            pace_status=pace,
            clarity_score=clarity,
            engagement_score=engagement,
            recommendation=recommendation,
            sample_count=len(samples),
        )
