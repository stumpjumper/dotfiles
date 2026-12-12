# dotfiles

One public repo, one `install.sh`, every machine and every user.

Absorbs [`stumpjumper/pi-dots`](https://github.com/stumpjumper/pi-dots) (emacs, bash aliases, `bin/`, host crontabs). Adds tmux, zsh, herdr, ssh config, and a thin bashrc.

This is **not** a dump of `/Users/alfred/.dotfiles`. No Sandia, no X11, no SSH keys, no tokens.

## Install

```bash
git clone https://github.com/stumpjumper/dotfiles.git ~/.dotfiles
~/.dotfiles/install.sh
```

Work Mac (or any hostname matching `^s[0-9]`):

```bash
~/.dotfiles/install.sh --work
```

`install.sh` will:

- Symlink zsh, emacs, tmux, `~/.bash_aliases`, and `~/bin` scripts
- Keep a real (non-symlink) `~/.bashrc` — Debian/Ubuntu distro file stays
- Skip `~/.bash_profile` when `~/.profile` exists, so login PATH is not hidden
- Copy `git/gitconfig` only if `~/.gitconfig` does not exist
- Add the `gh` credential helper if `gh` is on PATH
- Symlink `~/.ssh/config` to `ssh/config.home` or `ssh/config.work`
- Touch `~/.ssh/config.local` for keys and overrides
- On Darwin, symlink herdr `config.toml` (not sockets, logs, or `session.json`)
- Create `~/.config/dotfiles/local.sh` from the example if missing

Existing real files are backed up as `*.pre-dotfiles.YYYY-MM-DD`.

It does **not** `chsh`, `brew bundle`, or load crontab.

## Overlay

Machine- and user-only env lives in `~/.config/dotfiles/local.sh` (not in git).

Put bun, pnpm, grok, nanoclaw, and nano’s `/usr/local/bin` (docker CLI for non-interactive ssh) there. Shared aliases stay in `shell/aliases.sh`.

## SSH

| Profile | When | condor | others |
|---|---|---|---|
| `config.home` | Tailscale up | MagicDNS | MagicDNS (`turbo`, `buzon`, `b29`, `dynamo`, `ben`) |
| `config.work` | work Mac, no Tailscale | public IP `74.208.212.14` | MagicDNS via `ProxyJump condor` |

`Host nano` (local user on turbo, not MagicDNS) lives in `~/.ssh/config.local` on turbo **aal** only — see `ssh/config.local.turbo.example`.

**nano is a sandbox.** `install.sh` does not install ssh Host aliases for user `nano`, and it writes a fail-closed `~/.ssh/config` (`PubkeyAuthentication no`). Do not give nano a private key. Inbound `aal → nano@localhost` (docker context) uses nano’s `authorized_keys`, not outbound SSH.

No private keys in the repo. Identity files go in `~/.ssh/config.local`.

## Darwin packages

Optional, not run by `install.sh`:

```bash
brew bundle --file=~/.dotfiles/Brewfile        # turbo / home
brew bundle --file=~/.dotfiles/Brewfile.work   # work Mac
```

## Layout

```
install.sh
Brewfile  Brewfile.work
shell/    aliases.sh bash_aliases bashrc bash_profile zshrc zshenv local.sh.example
emacs/    emacs.el          ← pi-dots .emacs_simple
tmux/     tmux.conf         ← Ctrl-T prefix, OSC 52, truecolor
herdr/    config.toml       ← Darwin only
git/      gitconfig
ssh/      config.home  config.work  config.sandbox  config.local.turbo.example
bin/      from pi-dots
claude/   statusline.sh     ← Claude Code status line (see below)
          write_resume.py agents.py agent_status.py  ← handoff helper, `agents`, `wis`
hosts/    reference crontabs; not auto-applied
```

## Claude Code status line

`install.sh` links `claude/statusline.sh` to `~/.claude/scripts/statusline.sh`. It does
not touch `~/.claude/settings.json`; set this once per machine (needs `jq`):

```json
"statusLine": { "type": "command", "command": "bash ~/.claude/scripts/statusline.sh", "padding": 0 }
```

Shows context %, cache hit, plan usage, model, project, `~$` session estimate, `Δ$` last
rise and an 8-character plot of recent rises (`.` `·` `¯`). Field-by-field docs are in
the script header.

## Handoff helper, `agents`, `wis`

Also linked into `~/.claude/scripts/` (Python 3.7+, stdlib only), shared by Claude Code
and Grok Build:

- `write_resume.py`: the `/handoff` and `/handoff-resume` helper (the skills live in
  `~/.claude/skills/`, not here).
- `agents`: every Claude/Grok process on the machine, with uptime, last activity,
  idle/busy/stopped, tmux pane and project. Flags two agents in one project.
- `wis` ("where I stopped"): for the project under the cwd, whether to go back to a running
  agent, `/handoff-resume`, or `--resume` the last session. Built on `agents.py`.

## Machines

| Host | OS | Notes |
|---|---|---|
| turbo | macOS | users `aal` (bash, do not chsh yet) and `nano` (zsh; sandbox — no passwordless outbound SSH) |
| ben | macOS | home Mac |
| work Mac | macOS | hostname `^s[0-9]+`; SSH out only; `--work` |
| condor | Ubuntu 24.04 | jump host; bash; tmux 3.4, no herdr |
| buzon, b29, dynamo | Raspberry Pi | already on pi-dots emacs/aliases |

## Login shell

`aal` stays bash until that is its own theme. `install.sh` never calls `chsh`.
