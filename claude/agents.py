#!/usr/bin/env python3
"""agents — every Claude Code and Grok Build process running on this machine.

Read-only. For each one: agent, pid, user, uptime, last activity, state, tmux pane,
project and launch dir. Spots the session you forgot in another tmux window.

Sources: `ps` (the truth: what is running), ~/.claude/sessions/<pid>.json and
~/.grok/active_sessions.json (session id, launch dir, idle/busy), `lsof` (cwd when there
is no record), `tmux list-panes` (pane of each process, by walking parent pids),
transcripts under ~/.claude/projects and ~/.grok/sessions (last activity).
Other users' agents are listed from `ps`, but their details are not readable.

The project is the git top level of the launch dir (or the dir), the same rule as
write_resume.py. `wis` (agent_status.py) builds on running() below.

Usage: agents [-v]     Stdlib only.
"""

from __future__ import annotations

import argparse
import getpass
import importlib.util
import json
import os
import subprocess
import sys
import time
from calendar import timegm
from pathlib import Path
from urllib.parse import quote

HOME = Path.home()
AGENTS = ("claude", "grok")


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parent / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


wr = _load("write_resume")


# ---------------------------------------------------------------- formatting

def ago(t: float | None, suffix: str = " ago") -> str:
    if t is None:
        return "?"
    s = max(0, int(time.time() - t))
    if s < 90:
        return "just now" if suffix else "<2m"
    for unit, n in (("d", 86400), ("h", 3600), ("m", 60)):
        if s >= n:
            return f"{s // n}{unit}{suffix}"
    return "just now"


def when(t: float) -> str:
    return f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(t))} ({ago(t)})"


def tilde(p: Path | str) -> str:
    s = str(p)
    h = str(HOME)
    return "~" + s[len(h):] if s == h or s.startswith(h + "/") else s


def _lstart(txt: str) -> float | None:
    try:
        return float(timegm(time.strptime(" ".join(txt.split()), "%a %b %d %H:%M:%S %Y")))
    except ValueError:
        return None


# ---------------------------------------------------------------- processes

def _ps() -> dict[int, dict]:
    """Every process: pid -> {ppid, user, stat, start, comm}. lstart in UTC."""
    out = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,user=,stat=,lstart=,comm="], capture_output=True,
                         text=True, env={**os.environ, "LC_ALL": "C", "TZ": "UTC"}).stdout
    procs = {}
    for line in out.splitlines():
        f = line.split(None, 9)
        if len(f) < 10:
            continue
        try:
            procs[int(f[0])] = {"ppid": int(f[1]), "user": f[2], "stat": f[3],
                                "start": _lstart(" ".join(f[4:9])), "comm": f[9]}
        except ValueError:
            continue
    return procs


def _tmux_panes() -> dict[int, str]:
    """pane shell pid -> 'session:window.pane' for this user's tmux server."""
    try:
        out = subprocess.run(["tmux", "list-panes", "-a", "-F",
                              "#{pane_pid} #{session_name}:#{window_index}.#{pane_index}"],
                             capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return {}
    panes = {}
    for line in out.splitlines():
        pid, _, target = line.partition(" ")
        if pid.isdigit():
            panes[int(pid)] = target
    return panes


def _pane_of(pid: int, procs: dict, panes: dict) -> str | None:
    seen = set()
    while pid > 1 and pid not in seen:
        if pid in panes:
            return panes[pid]
        seen.add(pid)
        pid = procs.get(pid, {}).get("ppid", 0)
    return None


def _lsof_cwd(pid: int) -> str | None:
    try:
        out = subprocess.run(["lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"],
                             capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    for line in out.splitlines():
        if line.startswith("n"):
            return line[1:]
    return None


# ---------------------------------------------------------------- records

def _claude_records() -> dict[int, dict]:
    recs = {}
    for f in (HOME / ".claude" / "sessions").glob("*.json"):
        try:
            d = json.loads(f.read_text())
            recs[int(d["pid"])] = {"agent": "claude", "id": d.get("sessionId"), "cwd": d.get("cwd"),
                                   "start": _lstart(d.get("procStart", "")), "status": d.get("status")}
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return recs


def _grok_records() -> dict[int, dict]:
    recs = {}
    try:
        data = json.loads((HOME / ".grok" / "active_sessions.json").read_text())
    except (OSError, ValueError):
        return recs
    for r in data if isinstance(data, list) else []:
        try:
            st = r.get("pid_start")
            recs[int(r["pid"])] = {"agent": "grok", "id": r.get("session_id"), "cwd": r.get("cwd"),
                                   "start": st / 1e6 if isinstance(st, (int, float)) else None,
                                   "status": None}
        except (KeyError, ValueError, TypeError, AttributeError):
            continue
    return recs


def claude_encode(path: str) -> str:
    """Claude Code's ~/.claude/projects folder name for a launch dir."""
    return "".join(ch if ch.isascii() and ch.isalnum() else "-" for ch in path)


def _last_active(agent: str, cwd: str | None, sid: str | None) -> float | None:
    if not cwd or not sid:
        return None
    try:
        if agent == "claude":
            return (HOME / ".claude" / "projects" / claude_encode(cwd) / f"{sid}.jsonl").stat().st_mtime
        d = HOME / ".grok" / "sessions" / quote(cwd, safe="") / sid
        ts = [p.stat().st_mtime for p in d.iterdir() if p.is_file() and p.suffix in (".jsonl", ".json")]
        return max(ts) if ts else None
    except OSError:
        return None


def _project(cwd: str | None) -> Path | None:
    if not cwd or not Path(cwd).is_dir():
        return None
    root, _src = wr.project_root(Path(cwd))
    return root


# ---------------------------------------------------------------- public

def running() -> tuple[list[dict], list[dict]]:
    """(live agents, stale records). Each live agent: agent, pid, user, start, stopped, cwd,
    root, id, status, last, tmux. A stale record names a pid that is gone or was recycled
    (an agent that crashed, was killed, or died in a reboot)."""
    procs = _ps()
    panes = _tmux_panes()
    recs = {**_grok_records(), **_claude_records()}
    me = getpass.getuser()
    live, stale = [], []

    for pid, p in procs.items():
        agent = os.path.basename(p["comm"])
        if agent not in AGENTS:
            continue
        rec = recs.get(pid)
        if rec and (rec["agent"] != agent or (rec["start"] and p["start"]
                                               and abs(rec["start"] - p["start"]) > 3)):
            rec = None  # recycled pid
        mine = p["user"] == me
        cwd = (rec or {}).get("cwd") or (_lsof_cwd(pid) if mine else None)
        sid = (rec or {}).get("id")
        live.append({
            "agent": agent, "pid": pid, "user": p["user"], "start": p["start"],
            "stopped": "T" in p["stat"], "cwd": cwd, "root": _project(cwd), "id": sid,
            "status": (rec or {}).get("status"), "last": _last_active(agent, cwd, sid),
            "tmux": _pane_of(pid, procs, panes) if mine else None, "record": rec is not None,
        })

    live_pids = {r["pid"] for r in live if r["record"]}
    for pid, rec in recs.items():
        if pid not in live_pids:
            stale.append({**rec, "pid": pid, "root": _project(rec.get("cwd"))})
    live.sort(key=lambda r: (str(r["root"] or r["cwd"] or ""), r["start"] or 0))
    return live, stale


def _state(r: dict) -> str:
    if r["stopped"]:
        return "stopped"  # Ctrl-Z
    return r["status"] or "-"


def main() -> int:
    ap = argparse.ArgumentParser(description="Every Claude Code / Grok Build process on this machine.")
    ap.add_argument("-v", "--verbose", action="store_true", help="session ids, launch dirs, stale records")
    a = ap.parse_args()

    live, stale = running()
    me = getpass.getuser()
    if not live:
        print("No Claude or Grok processes running.")
    else:
        rows = [("AGENT", "PID", "UP", "ACTIVE", "STATE", "TMUX", "PROJECT")]
        for r in live:
            proj = r["root"].name if r["root"] else (tilde(r["cwd"]) if r["cwd"] else "?")
            if r["user"] != me:
                proj = f"[{r['user']}] {proj}"
            rows.append((r["agent"], str(r["pid"]), ago(r["start"], ""), ago(r["last"], "") if r["last"] else "?",
                         _state(r), r["tmux"] or "-", proj))
        widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]) - 1)]
        for row in rows:
            print("  ".join(c.ljust(w) for c, w in zip(row, widths)) + "  " + row[-1])

        # Same project twice = the thing /handoff and wis exist to prevent.
        by_root: dict[Path, list[dict]] = {}
        for r in live:
            if r["root"]:
                by_root.setdefault(r["root"], []).append(r)
        for root, rs in by_root.items():
            if len(rs) > 1:
                print(f"! {len(rs)} agents in {root.name}: "
                      + ", ".join(f"{r['agent']} {r['pid']}" for r in rs))

    if a.verbose:
        print()
        for r in live:
            sub = ""
            if r["root"] and r["cwd"] and Path(r["cwd"]).resolve() != r["root"]:
                sub = f"  (launched in {tilde(r['cwd'])})"
            print(f"{r['agent']:<6} {r['pid']:<6} {tilde(r['root']) if r['root'] else '?'}{sub}")
            print(f"       session {r['id'] or '?'}  started {when(r['start']) if r['start'] else '?'}")
        for s in stale:
            print(f"stale record: {s['agent']} pid {s['pid']}  {tilde(s['cwd']) if s['cwd'] else '?'}")
    elif stale:
        print(f"({len(stale)} stale record(s) from agents that exited uncleanly; -v lists them)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
