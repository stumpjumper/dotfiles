#!/usr/bin/env python3
"""wis — "where I stopped" for Claude Code + Grok Build in this project.

Read-only. First line: the state, in colour, and the command to run next.
Second line: why. -v adds the details; -h lists the states:

  RUNNING / HANDOFF / EXITED / CRASHED / STALE / NEW

EXITED vs CRASHED: a clean /exit removes the agent's running-record (~/.claude/sessions,
~/.grok/active_sessions.json); a reboot or kill leaves one behind naming the last session.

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

STATES = """states (first line of the output):
  RUNNING   an agent is still open here         -> go back to it (tmux attach / fg)
  HANDOFF   clean /handoff, nothing after it    -> start either agent, /handoff-resume
  EXITED    last session ended with /exit       -> claude -c (or grok -c)
  CRASHED   last session died without exiting   -> claude -c, then check git status
            (reboot, closed window, killed)
  STALE     a /handoff, but work went on after  -> claude -c (the handoff is out of date)
  NEW       nothing recorded here               -> start fresh"""

COLORS = {"RUNNING": "43;30", "HANDOFF": "42;30", "EXITED": "42;30", "CRASHED": "41;97",
          "STALE": "43;30", "NEW": "46;30"}


def continue_cmd(s: dict, here: Path) -> str:
    cmd = f"{s['agent']} -c"
    return cmd if s["cwd"] == here else f"cd {s['cwd']} && {cmd}"


def back_cmd(r: dict) -> str:
    if r.get("stopped"):
        return f"fg  (pid {r['pid']} is stopped with Ctrl-Z in its shell)"
    if r.get("tmux"):
        sess = r["tmux"].split(":")[0]
        verb = "switch-client" if os.environ.get("TMUX") else "attach"
        return f"tmux {verb} -t {sess}"
    return f"find its terminal (pid {r['pid']}, no tmux)"


def main() -> int:
    ap = argparse.ArgumentParser(description="Where I stopped: Claude/Grok state for this project.",
                                 epilog=STATES, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dir", nargs="?", default=".")
    ap.add_argument("-v", "--verbose", action="store_true", help="details: handoff path, sessions, records")
    a = ap.parse_args()

    here = Path(a.dir).expanduser().resolve()
    slug, _src, root = wr.project_slug(here)
    live_all, stale_all = ag.running()
    live_now = [{**r, "cwd": under(r["cwd"], root)} for r in live_all if under(r["cwd"], root)]
    dead = [{**r, "cwd": under(r["cwd"], root)} for r in stale_all if under(r["cwd"], root)]
    sessions = sorted(claude_sessions(root) + grok_sessions(root), key=lambda s: s["t"])
    last = sessions[-1] if sessions else None
    ho = live_handoff(slug, root)
    died = bool(last) and any(r.get("id") == last["id"] for r in dead)

    # --- state, next step, one line of why
    if live_now:
        r = live_now[0]
        state, step = "RUNNING", back_cmd(r)
        why = f"{r['agent']} pid {r['pid']}" + (f" in tmux {r['tmux']}" if r.get("tmux") else "")
        why += f"; {len(live_now)} agents open here!" if len(live_now) > 1 else "; don't start another one here"
    elif ho and (not last or last["t"] <= ho["t"] + GRACE):
        state, step = "HANDOFF", "claude (or grok), then /handoff-resume"
        why = f"handoff by {ho['by']}, {ago(ho['t'])}"
    elif died:
        state, step = "CRASHED", f"{continue_cmd(last, here)}   then check git status"
        why = f"{last['agent']} died {ago(last['t'])} without exiting (reboot, closed window or kill)"
        why += "; the handoff is older" if ho else ""
    elif ho:
        state, step = "STALE", continue_cmd(last, here)
        why = f"handoff by {ho['by']} {ago(ho['t'])}, but {last['agent']} kept working until {ago(last['t'])}"
    elif last:
        state, step = "EXITED", continue_cmd(last, here)
        why = f"{last['agent']} exited {ago(last['t'])}, no handoff"
    else:
        state, step, why = "NEW", "start fresh", "no sessions or handoff recorded here"

    color = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
    tag = f"\033[1;{COLORS[state]}m {state} \033[0m" if color else f"[{state}]"
    dim, off = ("\033[2m", "\033[0m") if color else ("", "")
    print(f"{tag}  {step}")
    print(f"{dim}{root.name}: {why}{off}")

    if not a.verbose:
        return 0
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
    for s in sessions:
        print(f"    {s['agent']:<6} {when(s['t'])}  {s['id']}  {s['cwd']}")
    for r in live_now:
        print(f"    process {r['agent']:<6} pid {r['pid']} live  {r['cwd']}")
    for r in dead:
        print(f"    record  {r['agent']:<6} pid {r['pid']} dead  {r['id']}  {r['cwd']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
