#!/usr/bin/env python3
"""wis — "where I stopped" for Claude Code + Grok Build in this project.

Read-only. Works out, from state the agents already keep, how to pick up:

  1. an agent is RUNNING here           -> go back to it, don't start another
  2. a live /handoff, nothing after it  -> /handoff-resume (either agent)
  3. a live /handoff, work after it     -> stale; continue that session instead
  4. no handoff                         -> continue the last session (claude/grok --resume)

Sources: ~/.claude/resume (via write_resume.py), ~/.claude/projects/*/*.jsonl,
~/.grok/sessions/<url-encoded cwd>/<id>/, and agents.py
(running processes: ps + ~/.claude/sessions + ~/.grok/active_sessions.json). The project is the git top level (or cwd), the same rule
as write_resume.py. Sessions started in a subfolder count; the command printed cds there.

Usage: wis [DIR] [-v]     Stdlib only.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
from pathlib import Path
from urllib.parse import unquote

HOME = Path.home()
GRACE = 10 * 60  # transcript writes this long after a handoff still count as "the same ending"

_spec = importlib.util.spec_from_file_location("agents", Path(__file__).resolve().parent / "agents.py")
ag = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ag)
wr = ag.wr
ago, when = ag.ago, ag.when


def under(path: str | None, root: Path) -> Path | None:
    if not path:
        return None
    try:
        p = Path(path).resolve()
    except OSError:
        return None
    return p if p == root or root in p.parents else None


# ---------------------------------------------------------------- Claude

def transcript_cwd(f: Path) -> str | None:
    """The session's LAUNCH dir: the cwd whose encoding is the transcript's folder name.
    (cwd in a transcript follows every `cd`, so the first one seen can be wrong.)
    Falls back to the first cwd seen."""
    first = None
    try:
        with f.open() as fh:
            for i, line in enumerate(fh):
                if i > 5000:
                    break
                if '"cwd"' not in line:
                    continue
                try:
                    c = json.loads(line).get("cwd")
                except ValueError:
                    continue
                if not c:
                    continue
                if ag.claude_encode(c) == f.parent.name:
                    return c
                first = first or c
    except OSError:
        pass
    return first


def claude_sessions(root: Path) -> list[dict]:
    """Newest transcript per ~/.claude/projects folder whose cwd is in this project."""
    out = []
    base = HOME / ".claude" / "projects"
    if not base.is_dir():
        return out
    for d in base.iterdir():
        files = sorted(d.glob("*.jsonl"), key=lambda p: p.stat().st_mtime) if d.is_dir() else []
        for f in reversed(files):  # newest transcript that records a cwd
            c = transcript_cwd(f)
            if c is None:
                continue
            cwd = under(c, root)
            if cwd:
                out.append({"agent": "claude", "id": f.stem, "cwd": cwd, "t": f.stat().st_mtime})
            break
    return out


# ---------------------------------------------------------------- Grok

def grok_sessions(root: Path) -> list[dict]:
    out = []
    base = HOME / ".grok" / "sessions"
    if not base.is_dir():
        return out
    for d in base.iterdir():
        cwd = under(unquote(d.name), root) if d.is_dir() else None
        if not cwd:
            continue
        for s in d.iterdir():
            if not s.is_dir():
                continue
            ts = [p.stat().st_mtime for p in s.iterdir() if p.is_file() and p.suffix in (".jsonl", ".json")]
            if ts:
                out.append({"agent": "grok", "id": s.name, "cwd": cwd, "t": max(ts)})
    return out


# ---------------------------------------------------------------- handoff

def live_handoff(slug: str, root: Path) -> dict | None:
    live = wr.matches(slug, wr.resume_dir())
    legacy = False
    if not live:
        live, legacy = wr.legacy_matches(root), True
    if not live:
        return None
    p = live[-1]
    # Old-style names predate the "written by" header; their folder says who wrote them.
    by = "grok" if p.parent == (HOME / ".grok" / "resume").resolve() else ("claude" if legacy else "?")
    try:
        head = p.read_text(errors="replace").splitlines()[0]
        if "written by " in head:
            by = head.split("written by ", 1)[1].split()[0]
    except (OSError, IndexError):
        pass
    return {"path": p, "t": p.stat().st_mtime, "by": by, "legacy": legacy, "count": len(live)}


# ---------------------------------------------------------------- main

def resume_cmd(s: dict, here: Path) -> str:
    cmd = f"{s['agent']} --resume {s['id']}"
    return cmd if s["cwd"] == here else f"cd {s['cwd']} && {cmd}"


def main() -> int:
    ap = argparse.ArgumentParser(description="Where I stopped: Claude/Grok state for this project.")
    ap.add_argument("dir", nargs="?", default=".")
    ap.add_argument("-v", "--verbose", action="store_true", help="list every session found")
    a = ap.parse_args()

    here = Path(a.dir).expanduser().resolve()
    slug, _src, root = wr.project_slug(here)
    live_all, stale_all = ag.running()
    live_now = [{**r, "cwd": under(r["cwd"], root)} for r in live_all if under(r["cwd"], root)]
    dead = [{**r, "cwd": under(r["cwd"], root)} for r in stale_all if under(r["cwd"], root)]
    sessions = sorted(claude_sessions(root) + grok_sessions(root), key=lambda s: s["t"])
    last = sessions[-1] if sessions else None
    ho = live_handoff(slug, root)

    B, R = ("", "") if os.environ.get("NO_COLOR") or not sys.stdout.isatty() else ("\033[1m", "\033[0m")
    print(f"{B}{root.name}{R}  ({root})")

    # --- verdict
    if live_now:
        for r in live_now:
            where = f", tmux {r['tmux']}" if r.get("tmux") else ""
            where += ", stopped (Ctrl-Z): fg in that shell" if r.get("stopped") else ""
            print(f"{B}→ {r['agent']} is RUNNING here{R} (pid {r['pid']}{where}). Go back to it; "
                  f"don't start another agent in this folder.")
    elif ho and (not last or last["t"] <= ho["t"] + GRACE):
        print(f"{B}→ Clean handoff: start either agent and run /handoff-resume{R}")
    elif ho:
        print(f"{B}→ Handoff is STALE: {last['agent']} kept working after it.{R} Continue that session:")
        print(f"    {resume_cmd(last, here)}")
        print(f"  (or /handoff-resume if you know the later work doesn't matter)")
    elif last:
        print(f"{B}→ No handoff: last was {last['agent']}, {ago(last['t'])}. Continue it:{R}")
        print(f"    {resume_cmd(last, here)}")
    else:
        print(f"{B}→ Nothing recorded here: fresh start.{R}")

    # --- details
    if ho:
        extra = ", legacy name" if ho["legacy"] else ""
        many = f", {ho['count']} live (newest used)" if ho["count"] > 1 else ""
        print(f"  handoff : by {ho['by']}, {when(ho['t'])}{extra}{many}")
        print(f"            {ho['path']}")
    else:
        print("  handoff : none live")
    for agent in ("claude", "grok"):
        mine = [s for s in sessions if s["agent"] == agent]
        if mine:
            s = mine[-1]
            sub = "" if s["cwd"] == root else f"  [in {s['cwd'].relative_to(root)}]"
            print(f"  {agent:<7} : last {when(s['t'])}  {s['id']}{sub}")
        else:
            print(f"  {agent:<7} : no sessions here")
    if dead and not live_now:
        newest_dead = {r["agent"] for r in dead}
        print(f"  note    : stale running-record(s) for {', '.join(sorted(newest_dead))} "
              f"(an agent exited without cleaning up — crash, closed window or reboot)")
    if a.verbose:
        for s in sessions:
            print(f"    {s['agent']:<6} {when(s['t'])}  {s['id']}  {s['cwd']}")
        for r in live_now:
            print(f"    process {r['agent']:<6} pid {r['pid']} live  {r['cwd']}")
        for r in dead:
            print(f"    record  {r['agent']:<6} pid {r['pid']} dead  {r['cwd']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
