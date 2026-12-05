"""Vercel Python function serving the Project 4 API (FastAPI).

scripts/build_vercel_bundle.py copies the backend package to ``.backend/src`` beside this file; nothing is
edited on the host. Requests reach it through the ``/api/publishing/v1/*`` rewrite in vercel.json.
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".backend" / "src"))

# Vercel's Neon integration sets DATABASE_URL (pooled) and DATABASE_URL_UNPOOLED (direct). The API needs the
# direct one: it sets the session time zone when connecting and psycopg uses prepared statements.
if not os.environ.get("P4_DATABASE_URL"):
    _url = os.environ.get("DATABASE_URL_UNPOOLED") or os.environ.get("DATABASE_URL")
    if _url:
        os.environ["P4_DATABASE_URL"] = _url

from publishing_studio.main import app  # noqa: E402, F401
