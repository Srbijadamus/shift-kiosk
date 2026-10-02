"""
preflight_guard.py — run this BEFORE any SQL script or test instance.

Added after a real incident: Backend/schema.sql carries `USE GSDDashboard;` on
line 15, so `sqlcmd -d <test-db> -i schema.sql` silently executes against the
LIVE database. The -d argument is not a fence. This script is.

Exit codes:
    0  clear
    2  at least one file targets a live database -> do not run it

Live databases (never touched, not even read):
    ShiftKioskDB, GSDDashboard
Allowed test databases:
    ShiftKioskTest, GSDDashboardTest, GSDDashboardCopyTest

BACKUP/RESTORE statements naming a live database are legitimate but OWNER-ONLY.
They are reported in their own section so they can never hide among real
failures, and they never make the guard pass silently.

Usage:
    python tools/preflight_guard.py --all
    python tools/preflight_guard.py sql/001_security_additive.sql
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

LIVE_DBS = ("ShiftKioskDB", "GSDDashboard")
TEST_DBS = ("ShiftKioskTest", "GSDDashboardTest", "GSDDashboardCopyTest")

USE_RE = re.compile(r"^\s*USE\s+\[?(\w+)\]?\s*;?", re.I | re.M)
DB_RE = re.compile(r"(?:Database\s*=\s*|database\s*=\s*)\[?(\w+)\]?", re.I)
OWNER_RE = re.compile(r"\b(BACKUP|RESTORE)\s+DATABASE\s+\[?(\w+)\]?", re.I)

NEWLINE = chr(10)


def _strip_comments(text: str) -> str:
    """A `USE` inside a comment is prose, not a statement. Blank comments out but
    keep the line count so reported line numbers stay correct."""
    def blank(match):
        return re.sub(r"[^" + NEWLINE + r"]", " ", match.group(0))

    text = re.sub(r"/\*.*?\*/", blank, text, flags=re.S)
    out = []
    for line in text.split(NEWLINE):
        stripped = line.lstrip()
        if stripped.startswith("--") or stripped.startswith(";") or stripped.startswith("#"):
            out.append("")
        else:
            out.append(line.split("--")[0])
    return NEWLINE.join(out)


def _is_live(name: str) -> bool:
    # GSDDashboardTest / GSDDashboardCopyTest must NOT match "GSDDashboard".
    return name in LIVE_DBS and name not in TEST_DBS


def _line_of(code: str, pos: int) -> int:
    return code[:pos].count(NEWLINE) + 1


def scan(path: Path, owner_only: list[str]) -> list[str]:
    problems: list[str] = []
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except Exception as exc:
        return [f"{path}: unreadable ({exc})"]

    code = _strip_comments(text)

    for m in OWNER_RE.finditer(code):
        if _is_live(m.group(2)):
            owner_only.append(
                f"{path.name}:{_line_of(code, m.start())}: "
                f"{m.group(1).upper()} DATABASE {m.group(2)} - OWNER-ONLY")

    for m in USE_RE.finditer(code):
        db = m.group(1)
        line = _line_of(code, m.start())
        if _is_live(db):
            problems.append(f"line {line}: `USE {db}` targets a LIVE database")
        elif db not in TEST_DBS and db.lower() != "master":
            problems.append(f"line {line}: `USE {db}` is neither a known live nor test database")

    for m in DB_RE.finditer(code):
        db = m.group(1)
        if _is_live(db):
            problems.append(
                f"line {_line_of(code, m.start())}: connection target `{db}` is a LIVE database")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="*")
    ap.add_argument("--all", action="store_true",
                    help="scan every .sql and every *config*.ini in the repo")
    args = ap.parse_args()

    targets: list[Path] = [Path(f) for f in args.files]
    if args.all or not targets:
        targets = sorted(set(list(ROOT.rglob("*.sql")) +
                             [p for p in ROOT.rglob("*.ini") if "config" in p.name.lower()]))

    all_problems: list[str] = []
    owner_only: list[str] = []
    print(f"preflight guard: {len(targets)} file(s)" + NEWLINE)
    for t in targets:
        if not t.exists():
            print(f"  SKIP  {t} (not found)")
            continue
        problems = scan(t, owner_only)
        try:
            rel = t.relative_to(ROOT)
        except ValueError:
            rel = t
        if problems:
            print(f"  FAIL  {rel}")
            for p in problems:
                print(f"          {p}")
            all_problems += problems
        else:
            print(f"  ok    {rel}")

    print()
    if owner_only:
        print("OWNER-ONLY (never run automatically, requires explicit approval):")
        for o in owner_only:
            print(f"  !  {o}")
        print()
    if all_problems:
        print(f"BLOCKED: {len(all_problems)} problem(s). Do not run these.")
        return 2
    print("All clear: no live-database target found.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
