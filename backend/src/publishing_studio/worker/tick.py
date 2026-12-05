"""One bounded run of the worker, for hosts without an always-on process (serverless functions).

A scheduler calls ``{prefix}/internal/worker-tick`` every few minutes. Each tick does the same work as the
persistent worker's loop — heartbeat, maintenance, claim due jobs with leases — for at most
``P4_WORKER_TICK_BUDGET_SECONDS``. If the next job comes due inside the budget (for example a "processing"
poll a few seconds away), the tick waits for it, so one tick can carry an upload from start to finish.
Ticks may overlap safely: claiming uses the same row locks, leases and fencing as the persistent worker.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from sqlalchemy import func, select

from ..context import AppContext
from ..db import session_scope
from ..models import PublishJob
from .engine import Worker

TICK_WORKER_ID = "serverless-tick"
MAX_WAIT_STEP = 10.0  # seconds; re-check the queue at least this often while waiting


def seconds_until_next_job(ctx: AppContext) -> float | None:
    with session_scope(ctx.factory) as db:
        nxt = db.execute(select(func.min(PublishJob.run_after)).where(PublishJob.state == "queued")).scalar()
    if nxt is None:
        return None
    return max(0.0, (nxt - ctx.clock.now()).total_seconds())


def run_tick(ctx: AppContext, *, budget_seconds: float | None = None,
             sleep: Callable[[float], None] = time.sleep,
             monotonic: Callable[[], float] = time.monotonic) -> dict:
    budget = ctx.settings.worker_tick_budget_seconds if budget_seconds is None else budget_seconds
    started = monotonic()
    worker = Worker(ctx, TICK_WORKER_ID)
    worker.heartbeat()
    worker.maintenance()
    waited = 0.0
    while True:
        remaining = budget - (monotonic() - started)
        if remaining <= 0:
            break
        if worker.run_once(limit=1):
            worker.heartbeat()
            continue
        due_in = seconds_until_next_job(ctx)
        # Stop when nothing is queued, or the next job is not due before this tick would have to end.
        if due_in is None or due_in >= remaining - 1:
            break
        pause = min(max(due_in, 0.5), MAX_WAIT_STEP)
        sleep(pause)
        waited += pause
    worker.heartbeat()
    return {"steps": worker.processed, "elapsed_seconds": round(monotonic() - started, 2),
            "waited_seconds": round(waited, 2), "next_job_in_seconds": seconds_until_next_job(ctx)}
