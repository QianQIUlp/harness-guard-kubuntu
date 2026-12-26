# Reference

How each part works, what is installed where, and how to change it. Start with the
[README](../README.md); the reasons behind the design are in [decisions/](decisions/).

## How it works

```text
claude / agy / antigravity / menu entries
  -> root-owned forwarder (~/.local/bin/{claude,agy}, /usr/local/bin/antigravity,
     /usr/lib/claude-desktop/claude-desktop)
  -> /usr/libexec/harness-guard/launcher AGENT (Python, runs as the owner; how to run each
     agent comes from /etc/harness-guard/agents/AGENT.toml)
       allowlisted environment, fetch GitHub token, close inherited descriptors,
       switch itself into the AppArmor profile, verify "(enforce)", set no_new_privs,
       enter a private mount namespace with its own /dev/pts (your other terminals
       don't exist inside), CLIs: bind a private dir over ~/.local/bin for the updater
  -> vendor binary; every child inherits the same profile
```

The profiles also attach by path (`~/.local/share/claude/versions/*`,
`claude-desktop.real`, `~/.local/state/agy/guard-bin/agy` and
`/opt/antigravity/antigravity`), so running a vendor binary directly is still confined.
A released agent runs as its vendor shipped it: the two attachments to vendor paths
(`versions/*`, `/opt/antigravity/antigravity`) come from `@{HG_ATTACH_*}` in
`/etc/apparmor.d/tunables/harness-guard`, which `harness-guard-apply` points at a path
that never exists once the agent has no receipt. Claude Code's attachment also stays
while Claude Desktop is guarded, because Desktop's guard can write `versions/`. If the
profile is missing or only complaining, the launcher refuses to start; it never falls
back to running unconfined.

Everything is one Debian package, `harness-guard_VERSION_all.deb`, built by
`tools/build-deb.sh`; dpkg owns every installed file.

| Path | Installed as |
| --- | --- |
| `apparmor/abstractions/harness-guard` | `/etc/apparmor.d/abstractions/harness-guard`: rules shared by every agent guard |
| `apparmor/abstractions/harness-guard-claude` | `/etc/apparmor.d/abstractions/harness-guard-claude`: Claude's own state, shared by both Claude guards |
| `apparmor/harness-guard-launcher` | `/etc/apparmor.d/harness-guard-launcher`: entry profile so a launch from a terminal switches cleanly |
| `apparmor/claude-code-guard` | `/etc/apparmor.d/claude-code-guard` |
| `apparmor/claude-desktop-guard` | `/etc/apparmor.d/claude-desktop-guard`: Desktop GUI, tray, portals, KWallet, Cowork |
| `apparmor/abstractions/harness-guard-electron` | `/etc/apparmor.d/abstractions/harness-guard-electron`: Chromium sandbox, Wayland, GPU, audio, tray, notifications and portals for the Electron apps |
| `apparmor/abstractions/harness-guard-antigravity` | `/etc/apparmor.d/abstractions/harness-guard-antigravity`: settings shared by the Antigravity app and agy (`~/.gemini/config`) |
| `apparmor/agy-guard` | `/etc/apparmor.d/agy-guard` |
| `apparmor/antigravity-guard` | `/etc/apparmor.d/antigravity-guard`: the Antigravity app, its language server and agents |
| `agents/*.toml` | `/etc/harness-guard/agents/`: how the launcher runs each agent |
| `etc/owner.toml` | `/etc/harness-guard/owner.toml`, written once (default in `/usr/share/harness-guard/`): the user, UID and home whose agents are guarded |
| `etc/policy.toml` | `/etc/harness-guard/policy.toml`, written once (default in `/usr/share/harness-guard/`): your path choices per agent |
| `bin/harness-guard` | `/usr/libexec/harness-guard/launcher`: the launcher |
| `bin/harness-guard-handoff`, `etc/systemd/harness-guard-handoff*` | `/usr/libexec/harness-guard/handoff`, started per request by the user socket unit in `/usr/lib/systemd/user`: starts agy in its own guard for Claude |
| `bin/harness-guard-apply` | `/usr/sbin/harness-guard-apply`: compiles the policy into `/etc/apparmor.d/harness-guard/` and reloads the profiles |
| `bin/harness-guard-setup` | `/usr/sbin/harness-guard-setup`: guards and releases agents, with a receipt per agent in `/var/lib/harness-guard/receipts/` |
| `console/` (program, QML, `qmldir`) | `/usr/lib/harness-guard/`, started as `/usr/bin/harness-guard-console` or "Harness Guard" in the menu: the console (below) |
| `console/org.harness-guard.policy` | `/usr/share/polkit-1/actions/`: lets the console run `harness-guard-apply` and `harness-guard-setup` through `pkexec`, admin password every time |
| `tools/check.sh` | also `/usr/libexec/harness-guard/check`, which the console runs |
| `bin/xdg-open`, `bin/bwrap` | `/usr/libexec/harness-guard/bin/` (first in the guarded `PATH`) |
| `etc/gitconfig` | `/etc/harness-guard/gitconfig` |
| `etc/gtk.gschema.override` | compiled into `/etc/harness-guard/gtk-schemas/` |
| `packaging/` | the package's maintainer scripts |

**Guarding an agent** is `harness-guard-setup guard AGENT`. It writes the forwarders,
diverts the packaged Desktop ELF to `claude-desktop.real`, moves the real `agy` to
`~/.local/state/agy/guard-bin/`, points `/usr/local/bin/antigravity` and the
Antigravity menu entry at the launcher, enables the agy hand-off socket, and sets up
Cowork's `vhost_vsock` access. The CLI forwarders `~/.local/bin/{claude,agy}` are
root-owned and immutable (`chattr +i`) so an agent can't replace them with an
unconfined program.

Before changing anything it records the original of each thing it touches (bytes, owner,
mode, times, immutable flag, symlink target, diversion, unit, device ACL) in
`/var/lib/harness-guard/receipts/AGENT.json`. The receipt is complete only when everything is
in place and the profiles are loaded. If a step fails, everything is undone. If the undoing
fails too, or the program is killed, the receipt stays incomplete: `status` reports a failure
until you guard or release the agent again, which continues from there.

Some steps only add a convenience, such as Cowork's device and the agy hand-off. If one of
those fails, the agent is guarded without it, and `guard`, `status` and the check say what will
not work and how to try again.

`harness-guard-setup release AGENT` puts the originals back and deletes the receipt. A file
someone else changed since (a reinstalled menu entry) is left as it is and reported, and if
Claude Code's original version was removed by an update, `claude` points at the version in use
instead. Installing the package guards every agent that is installed, except ones you released;
removing it releases every agent first.

`harness-guard-setup status` (`--json` for programs) lists the receipts, and so does the
console's Settings page, with Guard and Release per agent. Claude Code and Claude Desktop share
`~/.claude`, and the Antigravity app and agy share `~/.gemini/config`. If you guard only one of
a pair, it can leave a hook or an MCP server that the other one runs unguarded, so `status`
warns ([why it is allowed](decisions/0004-partial-guarding.md)).

## What an agent can and cannot do

For Claude Code and Claude Desktop; how the others differ is below. What is tested and what is
not is in the [threat model](threat-model.md).

| | Access |
| --- | --- |
| `~/src/**` | read, write, execute (children stay confined); from the policy |
| `~/.agents/skills` | read and execute; from the policy |
| `~/.claude*`; Desktop also `~/.config/Claude` | read/write (application state) |
| `/usr/**`, every NVM Node (the default first in `PATH`), `~/.cargo/bin`, `~/.rustup` | read and execute, no writes |
| Shell startup files, `~/.cargo/config.toml` | read only |
| Caches and temp | private: `~/.cache/claude-guard`, `/tmp/claude-<uid>` |
| GitHub | the launcher passes `GH_TOKEN` (from `gh auth token`) if the policy says so; `gh` and git HTTPS use it |
| npm and pnpm | your `~/.npmrc` is denied, because it can hold a login. Each guard has its own: `npm login` or `npm config set registry ...` once inside it. A project's `.npmrc` works as usual |
| Network | unrestricted TCP/UDP |
| Opening links and files | through the desktop portal, in your normal apps |
| Desktop only: the session | Wayland, audio, notifications, tray, file-chooser/settings/shortcut portals; reads menu entries and GTK settings |
| Desktop only: KWallet | open the wallet and `readPassword` ([limits](threat-model.md#accepted-limits)) |
| **Denied** | the rest of `$HOME`, including `~/.ssh`, `~/.gnupg`, cloud/browser/proxy configs, `~/.config/gh`, `~/.gitconfig`, `~/.npmrc`, and shell history; writes to shell startup files, autostart and systemd user units; sudo/su/pkexec; Docker/containerd sockets; other D-Bus services (systemd, Secret Service, ...) |

**agy** gets the same base rules and policy paths, plus its own state
(`~/.gemini/config`, `~/.gemini/antigravity-cli`). It never reaches the keyring: the
launcher sets `SSH_CONNECTION`, which makes agy keep its login in
`~/.gemini/antigravity-cli/antigravity-oauth-token` instead of the Secret Service (which
can't be limited to one entry). Sign in once inside the guard; sign-in may show a link
to open instead of opening the browser. The other guards can't read that folder.

**agy as Claude's subagent.** A guard can never switch into another one (the launcher
sets `no_new_privs`), so Claude can't start agy in `agy-guard` itself. Instead, `agy`
inside Claude's guards (the root-owned forwarder, also placed in Claude Code's private
`~/.local/bin`) runs the launcher, which sees it is inside a guard listed in agy's
`handoff_from` and passes the arguments, the working directory and its pipes to
`harness-guard-handoff` over `/run/user/<uid>/harness-guard-handoff.sock`. That service,
outside the guards, starts `harness-guard agy` exactly as a terminal would, returns the
exit status, and stops agy if the caller goes away. agy runs with its own guard and
login; Claude never gets agy's files. Only Claude's guards can reach the socket, the
service checks the caller's AppArmor label, the working directory must be one the
caller can read, and a terminal is never passed (agy's output must be a pipe or file).
[Why it is a socket](decisions/0002-handoff.md).

**The Antigravity app** (Electron in `/opt/antigravity`) runs in its own guard, with its
language server, agents, terminals and MCP servers. It gets the same base rules and
policy paths, `~/.config/Antigravity`, `~/.gemini/config` and its own
`~/.gemini/antigravity` (conversations and login). Its browser agent drives hidden
tabs inside the app, so Chrome is not involved. Its language server asks the Secret
Service for its login first; the guard refuses (without logging it, since it happens on
every start), and it keeps the login in its own file in `~/.gemini/antigravity`
instead. Sign in once inside the guard; the sign-in page opens in your normal browser.
The `SSH_CONNECTION` trick used for agy doesn't work here: it switches the app to a
paste-the-code sign-in that the app never shows. Its cookies use Chromium's built-in
key (`--password-store=basic`) instead of KWallet. `/opt/antigravity`
is read-only inside the guard: the app's updater does nothing for this kind of install,
so install new versions as before, outside the guard, then choose "Guard again" in
the console's Settings, or run `sudo harness-guard-setup guard antigravity`
(`check.sh` reports when the command or menu entry no longer uses the launcher). The
app's "install Antigravity IDE" wizard is blocked, because it would write an unguarded
IDE into `~/.local/share`. Your own use of the app is limited to the work areas too.

Claude Code's own bubblewrap sandbox (`sandbox.enabled`) is not supported inside the
guard and must stay disabled. AppArmor enforces the boundary instead. `bin/bwrap`
exists only so that GTK's image loader (Glycin) falls back to unsandboxed decoding,
which is still confined by the guard. Glycin falls back only on that specific namespace error.

## Use

```bash
./install.sh               # build the package from this checkout and apt install it
tools/check.sh             # as the owner, from a normal terminal
./install.sh uninstall     # apt remove: releases every agent, then removes the package
./install.sh purge         # also removes /etc/harness-guard and /var/lib/harness-guard
```

Run `install.sh` as yourself: it builds the package with `fakeroot` and only `apt`
runs through `sudo`, so nothing in this checkout runs as root directly. A release's
`.deb` installs the same way (`sudo apt install ./harness-guard_*_all.deb`, or Discover)
and removes with `sudo apt remove harness-guard`. Quit Claude Code, Claude Desktop,
Antigravity and agy before installing or removing; the package refuses otherwise.
Installing over the old `/usr/local` layout of `install.sh` (before 0.7) first undoes
that layout, so the receipts record the original machine.
**This repository is inside `~/src`, so Claude can edit it. Read `git diff` before every
`./install.sh`**: the package built from it runs as root. Editing this repository
changes nothing until the package is installed. Inside the guard, sudo is denied, so
Claude can propose changes here but cannot apply them.
Removing the package keeps `/etc/harness-guard/{owner,policy}.toml` and the agents you
released by name (in `/var/lib/harness-guard/released/`) until purge; the console's
history in `~/.local/state/harness-guard-console` is yours and stays.

`claude update`, `claude install <version>` and `agy update` work normally. The updaters
write into `~/.local/state/{claude,agy}/guard-bin`, which the launcher shows as
`~/.local/bin`.
Desktop package updates go to the diverted `.real` file and need no action.

**Console:** `harness-guard-console` (PyQt6 + Qt Quick) opens on an overview where
each agent's state is a colour: red is open (not guarded or not enforcing), ink is
running, paper is idle. Each agent has its own page: Start (CLI agents open in Konsole
in a folder you pick) or Stop, its numbers, its reach (the policy paths, edited in
place), what it was refused in the last 24 hours, and its log. Activity follows every
denial live and shows 30 days of counts; Integrity runs the check and keeps past runs.
Edits collect into a draft across agents. Applying shows the policy and compiled-rule
diff first, then `pkexec` asks for your password and `harness-guard-apply --replace`
installs exactly that text (keeping `policy.toml.bak`), refusing if `policy.toml`
changed since the console read it. Closing the window leaves it in the tray, where it
notifies you when a guard opens, a check starts failing, or an agent is refused
(Settings turns this off, or starts it at login). History and settings are in
`~/.local/state/harness-guard-console`. Start always runs the launcher, never the
agent's entry point, so it fails closed; its error output also goes to the journal
(`journalctl -t harness-guard-AGENT`), and a CLI's window stays open when it fails. The
console runs as you, unguarded, offers no D-Bus or socket API, and refuses to start unless it
is the root-owned installed copy. Settings shows the installed package and each agent's
receipt, with Guard and Release through `pkexec harness-guard-setup`. Activity offers "Allow…"
only as a draft entry for review, and never for `~/.*` paths, since an agent chooses what it
gets denied. Activity needs your user to read the kernel journal (as `check.sh` does).

**Choosing paths per agent:** use the console, or edit the policy and apply it:

```bash
sudo -e /etc/harness-guard/policy.toml
sudo harness-guard-apply
```

Running agents get the new rules within a second, without a restart. A file that an agent
already has open stays open to it: the rules count from the next time it opens one. If
anything fails, the files and the loaded rules are as they were before.

Each entry is a directory (ending in `/`) or a single file, with access `none`, `r`, `rx`, `rw`
or `rwx`. Where entries overlap, the one with the longest path decides, so a narrower one makes
an exception in a wider grant:

```toml
{ path = "~/src/", access = "rwx" },
{ path = "~/src/site/prod/", access = "r" },
{ path = "~/src/site/keys/", access = "none" },
```

- The folders above an exception (`~/src/site/` here) can't be renamed or removed by the agent,
  because that would take the exception away. It can still work inside them.
- Nothing below an exception can be granted again; list its siblings instead.
- The compiler refuses globs, symlinks, grants covering your whole home folder, and exceptions
  on disks where a file can have a second name (ones that ignore case, and some Btrfs layouts).
- It also refuses write access to what unguarded programs run or read their settings from: all of
  `~/.config`, `~/.local`, `~/.cache`, `~/bin` and `~/snap`, shell startup files,
  toolchains, `~/.gitconfig`, `~/.agents` and more.
- Keys, wallets and browser profiles stay denied whatever the policy says.

The reasons are in [decision 3](decisions/0003-narrowing-access.md).

**Is it on?** `harness-guard-apply --verify` needs no root. It compiles every profile again from
the files on disk, compares the hash with that of what the kernel enforces, and checks that the
policy still compiles to those files. It exits with 0 for yes, 1 for no and 2 when it can't tell
([how](decisions/0005-attestation.md)). `tools/check.sh` includes this, and also tries to reach
what the guards deny, first outside them and then inside.
