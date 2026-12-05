"""Run the persistent publishing worker: ``python -m publishing_studio.worker``."""

from __future__ import annotations

import logging
import signal
import threading

from ..config import get_settings
from ..context import build_context
from ..security import configure_logging
from .engine import Worker

log = logging.getLogger("publishing_studio.worker")


def main() -> None:
    configure_logging()
    settings = get_settings()
    ctx = build_context(settings)
    worker = Worker(ctx)
    stop = threading.Event()

    def _stop(signum, _frame):
        log.info("signal %s received; finishing the current step and stopping", signum)
        worker.stopping = True
        stop.set()

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)
    log.info("worker %s started mode=%s poll=%ss storage=%s", worker.worker_id, settings.mode,
             settings.worker_poll_seconds, ctx.storage.kind)
    last_maintenance = 0.0
    import time

    while not stop.is_set():
        try:
            worker.heartbeat()
            if time.monotonic() - last_maintenance > 60:
                worker.maintenance()
                last_maintenance = time.monotonic()
            # Drain due work, then sleep until the next poll.
            while not stop.is_set() and worker.run_once(limit=1):
                worker.heartbeat()
        except Exception:  # noqa: BLE001 - e.g. DB outage: log, back off, keep running
            log.exception("worker loop error; retrying after poll interval")
        stop.wait(settings.worker_poll_seconds)
    try:
        worker.heartbeat(stopped=True)
    except Exception:  # noqa: BLE001
        log.warning("could not record worker stop")
    log.info("worker %s stopped after %d job steps", worker.worker_id, worker.processed)


if __name__ == "__main__":
    main()
