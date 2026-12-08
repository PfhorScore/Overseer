"""Collection orchestration. One process snapshot, many read-only collectors."""

import time
from typing import Callable, List, Optional

from .model import Level, Row, Snapshot, State
from .proc import ProcessSnapshot, take_snapshot

# Populated by agents/__init__.py. Each collector is a pure function of one
# process snapshot plus local read-only files.
Collector = Callable[[ProcessSnapshot], List[Row]]
COLLECTORS: List[Collector] = []


def register(collector: Collector) -> None:
    COLLECTORS.append(collector)


_STATE_ORDER = {State.WAITING: 0, State.BUSY: 1, State.IDLE: 2}


def collect(snapshot: Optional[ProcessSnapshot] = None, warn: float = 240.0,
            limit: float = 300.0) -> Snapshot:
    snap = snapshot or take_snapshot()
    rows: List[Row] = []
    warnings: List[str] = []

    for collector in COLLECTORS:
        try:
            rows.extend(collector(snap))
        except Exception as exc:  # one broken agent source must not kill the bar
            warnings.append("%s: %s: %s" % (collector.__module__, type(exc).__name__, exc))

    now = time.time()
    rows.sort(key=lambda r: (
        _STATE_ORDER.get(r.state, 9),
        r.last_activity * -1,
        r.title.lower(),
    ))
    return Snapshot(rows=rows, collected_at=now, warnings=warnings)


# Register built-in collectors once, after `register` is defined.
from . import agents as _agents  # noqa: E402,F401
