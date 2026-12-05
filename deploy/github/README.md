# Scheduler for the hosted demo (copy)

`project4-worker-tick.yml` wakes the hosted demo's publishing worker every 15 minutes and keeps the schedule from
being paused for inactivity. The active copy runs from `main` of
[Obaiz1/signalspend-ai](https://github.com/Obaiz1/signalspend-ai/blob/main/.github/workflows/project4-worker-tick.yml),
where the repository variable `P4_WORKER_TICK_URL` and secret `P4_WORKER_TICK_SECRET` are set.

It is kept here outside `.github/workflows/` on purpose, so it does not run twice: every run wakes the free Neon
database, and two schedulers would use up its monthly compute allowance twice as fast. To move the scheduler to this
repository, copy the file to `.github/workflows/`, set the same variable and secret here, and delete the workflow
from Obaiz1/signalspend-ai. See [docs/DEPLOYMENT.md](../../docs/DEPLOYMENT.md#hosted-demo-on-vercel).
