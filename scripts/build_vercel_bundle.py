"""Assemble a plain, self-contained folder that the Vercel CLI can deploy as the hosted demo.

    python project4/scripts/build_vercel_bundle.py --out <empty folder outside OneDrive>

The folder holds the Next.js frontend, the Vercel function and config from deploy/vercel/, and a copy of the
backend package under .backend/src. Files are copied byte for byte into ordinary files, which also avoids
OneDrive placeholders (reparse points) that some tools treat as symlinks. Nothing secret is copied.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
BACKEND_SRC = ROOT / "backend" / "src"
TEMPLATE = ROOT / "deploy" / "vercel"

SKIP_NAMES = {"node_modules", ".next", "test-results", "playwright-report", "e2e", "__pycache__", ".env",
              ".env.local", "Dockerfile", "playwright.config.ts", "tsconfig.tsbuildinfo", ".data"}
SKIP_SUFFIXES = {".pyc", ".log"}


def _copy_tree(src: Path, dst: Path) -> int:
    count = 0
    for path in sorted(src.rglob("*")):
        rel = path.relative_to(src)
        if any(part in SKIP_NAMES or part.startswith(".env") for part in rel.parts):
            continue
        if path.suffix in SKIP_SUFFIXES or path.is_dir():
            continue
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(path.read_bytes())
        count += 1
    return count


def build(out: Path) -> dict[str, int]:
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out} is not empty; choose a new folder")
    if ROOT in out.resolve().parents or out.resolve() == ROOT:
        raise SystemExit("choose an output folder outside the repository")
    out.mkdir(parents=True, exist_ok=True)
    counts = {
        "frontend": _copy_tree(FRONTEND, out),
        "deploy": _copy_tree(TEMPLATE, out),
        "backend": _copy_tree(BACKEND_SRC / "publishing_studio", out / ".backend" / "src" / "publishing_studio"),
    }
    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    counts = build(args.out)
    print(f"bundle written to {args.out}: " + ", ".join(f"{k} {v} files" for k, v in counts.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
