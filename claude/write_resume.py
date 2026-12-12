#!/usr/bin/env python3
"""Write, find or consume a /handoff resume. Shared by Claude Code and Grok Build.

Default:     read the body from stdin, write `<slug>.<YYYYMMDD-HHMMSS>.md`, print its path.
             Any older live resume for the same project is first moved to consumed/.
--find:      print the newest LIVE resume for the project (exit 0); exit 2 if only a
             consumed copy exists; exit 1 if none. Falls back to pre-2026-11-10 resumes
             (old `<basename>.<stamp>.md` names in ~/.claude/resume or ~/.grok/resume),
             with a "legacy" note on stderr.
--consume P: move a resume you have read into consumed/ (refuses paths outside the
             resume dirs).
--slug:      print '<slug>\t<source>' and exit.
--agent A:   who is writing (claude, grok, ...). Recorded in the header only.

One store for every agent: ~/.claude/resume/ (override AGENT_RESUME_DIR), consumed copies
in ~/.claude/resume/consumed/. A handoff written by one agent is found by the other.
The slug is the basename of the git top level if the cwd is in a repo, else of the cwd,
plus a 6-hex hash of the resolved path, so two dirs with the same name never collide and
~/projects/x and its symlink target are the same project. Override: AGENT_PROJECT_SLUG.
Stdlib only.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

STAMP = re.compile(r"\d{8}-\d{6}")


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9._-]+", "-", text.strip().lower()).strip("-")


def resume_dir() -> Path:
    val = os.environ.get("AGENT_RESUME_DIR")
    return Path(val).expanduser().resolve() if val else (Path.home() / ".claude" / "resume").resolve()


def archive_dir() -> Path:
    return resume_dir() / "consumed"


def legacy_dirs() -> list[Path]:
    """Live-resume dirs used before the shared store (old naming scheme)."""
    dirs = [resume_dir(), (Path.home() / ".grok" / "resume").resolve()]
    return [d for d in dirs if d.is_dir()]


def project_root(cwd: Path) -> tuple[Path, str]:
    try:
        out = subprocess.run(
            ["git", "-C", str(cwd), "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, timeout=5,
        )
        if out.returncode == 0 and out.stdout.strip():
            return Path(out.stdout.strip()).resolve(), "git"
    except (OSError, subprocess.SubprocessError):
        pass
    return cwd.resolve(), "cwd"


def project_slug(cwd: Path) -> tuple[str, str, Path]:
    root, source = project_root(cwd)
    override = os.environ.get("AGENT_PROJECT_SLUG")
    if override and _norm(override):
        return _norm(override), "env:AGENT_PROJECT_SLUG", root
    name = _norm(root.name) or "root"
    tag = hashlib.sha256(str(root).encode()).hexdigest()[:6]
    return f"{name}-{tag}", f"{source}:{root}", root


def _stamp_key(slug: str, path: Path) -> str:
    rest = path.name[len(slug) + 1 : -3]
    return rest if STAMP.fullmatch(rest) else ""


def matches(slug: str, directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    found = [p for p in directory.glob(f"{slug}.*.md") if p.is_file() and _stamp_key(slug, p)]
    return sorted(found, key=lambda p: _stamp_key(slug, p))


def legacy_matches(root: Path) -> list[Path]:
    """Old helpers named files `<basename lowercased, spaces->dashes>.<stamp>.md`."""
    old = root.name.lower().replace(" ", "-")
    found: list[Path] = []
    for d in legacy_dirs():
        found += matches(old, d)
        bare = d / f"{old}.md"  # oldest untimestamped Claude form
        if bare.is_file():
            found.append(bare)
    return sorted(found, key=lambda p: p.stat().st_mtime)


def consume(path_text: str) -> int:
    path = Path(path_text).expanduser().resolve()
    if path.parent not in legacy_dirs() or not path.is_file() or path.suffix != ".md":
        allowed = ", ".join(str(d) for d in legacy_dirs())
        print(f"not a live resume in {allowed}: {path}", file=sys.stderr)
        return 1
    archive_dir().mkdir(parents=True, exist_ok=True)
    dest = archive_dir() / path.name
    shutil.move(str(path), str(dest))
    print(dest)
    return 0


def find(slug: str, root: Path) -> int:
    live, archived = matches(slug, resume_dir()), matches(slug, archive_dir())
    if live:
        if len(live) > 1:
            print(f"warning: {len(live)} live resumes for {slug!r}; using newest", file=sys.stderr)
            for p in live:
                print(f"  {p}", file=sys.stderr)
        print(live[-1])
        return 0
    old = legacy_matches(root)
    if old:
        print(f"legacy: pre-shared-store resume (old naming) for {root.name!r}", file=sys.stderr)
        if len(old) > 1:
            for p in old:
                print(f"  {p}", file=sys.stderr)
        print(old[-1])
        return 0
    if archived:
        print(f"error: no live resume for {slug!r}; newest consumed copy: {archived[-1]}",
              file=sys.stderr)
        return 2
    print(f"no resume for {slug!r}", file=sys.stderr)
    others = sorted(p.name for d in legacy_dirs() for p in d.glob("*.md"))
    if others:
        print("other live resumes: " + ", ".join(others), file=sys.stderr)
    return 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cwd", default=os.getcwd())
    ap.add_argument("--find", action="store_true")
    ap.add_argument("--slug", action="store_true")
    ap.add_argument("--consume", metavar="PATH")
    ap.add_argument("--agent", default="claude" if os.environ.get("CLAUDECODE") else "unknown")
    args = ap.parse_args()

    if args.consume:
        return consume(args.consume)

    slug, source, root = project_slug(Path(args.cwd))
    if args.slug:
        print(f"{slug}\t{source}")
        return 0
    if args.find:
        return find(slug, root)

    body = sys.stdin.read()
    if not body.strip():
        print("empty resume body on stdin", file=sys.stderr)
        return 1
    now = datetime.now()
    directory = resume_dir()
    directory.mkdir(parents=True, exist_ok=True)
    dest = directory / f"{slug}.{now:%Y%m%d-%H%M%S}.md"
    for old in matches(slug, directory) + legacy_matches(root):
        archive_dir().mkdir(parents=True, exist_ok=True)
        shutil.move(str(old), str(archive_dir() / old.name))
        print(f"moved {old} -> consumed/", file=sys.stderr)
    header = (
        f"# {slug} resume — {now:%Y-%m-%d %H:%M} — written by {_norm(args.agent) or 'unknown'}\n\n"
        f"_project: {source}_\n\n"
        f"**After reading, consume it:** "
        f"`python3 {Path(__file__).resolve()} --consume {dest}`\n\n"
    )
    dest.write_text(header + body.lstrip("\n"), encoding="utf-8")
    print(dest)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
