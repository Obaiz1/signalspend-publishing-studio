"""Local development runner for Project 4 (Windows, macOS, Linux). Standard library only.

  python scripts/dev.py setup     create backend/.venv from the lock file, npm ci, generate sample media
  python scripts/dev.py db        start (or create) the dev Postgres container on 127.0.0.1:5434
  python scripts/dev.py migrate   alembic upgrade head
  python scripts/dev.py up        API :8004 + worker + Next.js dev :3004 in DEMO mode (Ctrl+C stops all three)
  python scripts/dev.py check     backend tests + ruff, frontend typecheck + lint

Open http://localhost:3004 (use "localhost", not 127.0.0.1: the API checks the Origin header against
P4_PUBLIC_ORIGIN). Everything runs in demo mode: no Google, no R2, no external calls.
For the containerised stack use `docker compose up --build` from the repository root instead.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND, FRONTEND = ROOT / "backend", ROOT / "frontend"
WIN = os.name == "nt"
VENV_PY = BACKEND / ".venv" / ("Scripts/python.exe" if WIN else "bin/python")
NPM = "npm.cmd" if WIN else "npm"
NPX = "npx.cmd" if WIN else "npx"
DB_CONTAINER = "p4-postgres-dev"
DEMO_ENV = {
    "P4_MODE": "demo",
    "P4_PUBLIC_ORIGIN": "http://localhost:3004",
    "P4_API_ORIGIN": "http://localhost:8004",
    "P4_WORKER_POLL_SECONDS": "2",
}


def run(cmd: list[str], cwd: Path = ROOT, env: dict | None = None) -> None:
    print("+", " ".join(str(c) for c in cmd))
    subprocess.run(cmd, cwd=cwd, env={**os.environ, **(env or {})}, check=True)


def setup() -> None:
    if not VENV_PY.exists():
        run([sys.executable, "-m", "venv", str(BACKEND / ".venv")])
    run([str(VENV_PY), "-m", "pip", "install", "--upgrade", "pip"])
    run([str(VENV_PY), "-m", "pip", "install", "-r", "requirements.lock.txt"], cwd=BACKEND)
    run([str(VENV_PY), "-m", "pip", "install", "--no-deps", "-e", "."], cwd=BACKEND)
    run([str(VENV_PY), "-m", "pip", "install", "imageio-ffmpeg==0.8.2"])  # only for the sample-media generator
    run([NPM, "ci", "--no-audit", "--no-fund"], cwd=FRONTEND)
    run([str(VENV_PY), "scripts/make_sample_media.py"])
    print("\nSetup done. Next: python scripts/dev.py db && python scripts/dev.py migrate && python scripts/dev.py up")


def db() -> None:
    if not shutil.which("docker"):
        sys.exit("Docker is required for the dev database (or point P4_DATABASE_URL at your own Postgres 15+).")
    state = subprocess.run(["docker", "inspect", "-f", "{{.State.Running}}", DB_CONTAINER],
                           capture_output=True, text=True)
    if state.returncode != 0:
        run(["docker", "run", "-d", "--name", DB_CONTAINER, "-p", "127.0.0.1:5434:5432",
             "-e", "POSTGRES_USER=publisher", "-e", "POSTGRES_PASSWORD=local-dev-only", "-e", "POSTGRES_DB=publishing",
             "postgres:17-alpine"])
    elif state.stdout.strip() != "true":
        run(["docker", "start", DB_CONTAINER])
    for _ in range(30):
        if subprocess.run(["docker", "exec", DB_CONTAINER, "pg_isready", "-U", "publisher", "-d", "publishing"],
                          capture_output=True).returncode == 0:
            print("Postgres is ready on 127.0.0.1:5434 (dev-only credentials).")
            return
        time.sleep(1)
    sys.exit("Postgres did not become ready.")


def migrate() -> None:
    run([str(VENV_PY), "-m", "alembic", "upgrade", "head"], cwd=BACKEND, env=DEMO_ENV)


def up() -> None:
    env = {**os.environ, **DEMO_ENV}
    procs = [
        subprocess.Popen([str(VENV_PY), "-m", "uvicorn", "publishing_studio.main:app", "--host", "127.0.0.1",
                          "--port", "8004"], cwd=BACKEND, env=env),
        subprocess.Popen([str(VENV_PY), "-m", "publishing_studio.worker"], cwd=BACKEND, env=env),
        subprocess.Popen([NPM, "run", "dev"], cwd=FRONTEND, env=env),
    ]
    print("\nAPI http://localhost:8004  ·  worker  ·  web http://localhost:3004   (Ctrl+C to stop)\n")
    try:
        while all(p.poll() is None for p in procs):
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        for p in procs:
            if p.poll() is None:
                if WIN:  # npm.cmd starts node as a child process: stop the whole tree
                    subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
                else:
                    p.send_signal(signal.SIGINT)
        for p in procs:
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()


def check() -> None:
    run([str(VENV_PY), "-m", "pytest", "-q"], cwd=BACKEND)
    run([str(VENV_PY), "-m", "ruff", "check", "."], cwd=BACKEND)
    run([NPM, "run", "check"], cwd=FRONTEND)


COMMANDS = {"setup": setup, "db": db, "migrate": migrate, "up": up, "check": check}

if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in COMMANDS:
        print(__doc__)
        sys.exit(2)
    COMMANDS[sys.argv[1]]()
