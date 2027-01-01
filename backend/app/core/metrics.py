"""Lightweight in-process counters and stage duration summaries (no Prometheus server)."""

from __future__ import annotations

import math
import threading
from collections import defaultdict, deque
from typing import Any

_lock = threading.Lock()
_counters: dict[str, int] = defaultdict(int)
_timings_ms: dict[str, deque[float]] = defaultdict(lambda: deque(maxlen=1000))


def _format_metric_key(name: str, labels: dict[str, Any]) -> str:
    if not labels:
        return name
    parts = ",".join(f"{k}={labels[k]}" for k in sorted(labels))
    return f"{name}{{{parts}}}"


def increment_counter(name: str, value: int = 1, **labels: Any) -> None:
    """Increment a thread-safe in-process counter."""
    key = _format_metric_key(name, labels)
    with _lock:
        _counters[key] += value


def observe_duration_ms(name: str, duration_ms: float) -> None:
    """Record a non-negative duration observation in milliseconds."""
    with _lock:
        _timings_ms[name].append(max(0.0, float(duration_ms)))


def _percentile(ordered: list[float], p: float) -> float:
    if not ordered:
        return 0.0
    rank = max(1, math.ceil((p / 100.0) * len(ordered)))
    return round(ordered[min(rank - 1, len(ordered) - 1)], 2)


def snapshot_metrics() -> dict[str, Any]:
    """Return a JSON-serializable snapshot of counters and stage timing summaries."""
    with _lock:
        counters = dict(sorted(_counters.items()))
        timings: dict[str, dict[str, float | int]] = {}
        for name, samples in sorted(_timings_ms.items()):
            ordered = sorted(samples)
            if not ordered:
                continue
            timings[name] = {
                "count": len(ordered),
                "avg_ms": round(sum(ordered) / len(ordered), 2),
                "p50_ms": _percentile(ordered, 50.0),
                "p95_ms": _percentile(ordered, 95.0),
            }
    return {
        "note": "In-process counters only (resets on restart; single-instance Render free tier).",
        "counters": counters,
        "timings_ms": timings,
    }


def reset_metrics() -> None:
    """Clear all in-process metrics (for unit tests)."""
    with _lock:
        _counters.clear()
        _timings_ms.clear()
