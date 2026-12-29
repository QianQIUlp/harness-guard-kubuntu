# harness-guard

[![CI](https://github.com/QianQIUlp/harness-guard-kubuntu/actions/workflows/ci.yml/badge.svg)](https://github.com/QianQIUlp/harness-guard-kubuntu/actions/workflows/ci.yml)

Kernel-enforced limits for AI coding agents on a Kubuntu desktop: Claude Code, Claude
Desktop, the Antigravity app and its CLI (`agy`).

A coding agent runs code as you, and the text it reads can decide which code. Asking the
agent to behave is not a limit, and the sandboxes built into agents cover only part of
them: Claude Code's own covers shell commands but not hooks or MCP servers, and its docs say it
["isn't a security boundary"](https://code.claude.com/docs/en/sandboxing). harness-guard puts
the whole agent, and everything it starts, inside an AppArmor profile that it can't leave or
change:

- **It can't read what is private:** SSH keys, cloud and browser credentials, the wallet's
  files, shell history, and documents outside the work areas you choose.
- **It can't get out:** no sudo, no Docker or systemd to act for it, no file planted where your
  shell or your login would run it.
- **It stays useful:** toolchains, GitHub, the agents' own updates, and the desktop apps' tray,
  notifications and file dialogs keep working. You can change what an agent may reach while it runs.

## How it works

```mermaid
flowchart LR
  you(["claude"]) --> launch["launcher"] --> agent
  policy[/"policy.toml"/] --> apply["compiler"] --> kernel{{"AppArmor"}}
  subgraph guard["claude-code-guard"]
    agent["agent"] --> kids["shells, hooks,<br/>MCP servers"]
  end
  kernel -.->|"checks every file,<br/>socket, D-Bus call"| guard
  kids -.->|"hand-off"| agy["agy, in its<br/>own guard"]
  agy ~~~ room[" "]
  style room fill:none,stroke:none
```

The `claude` command is a root-owned forwarder to the launcher. The launcher clears the
environment, enters the profile, asks the kernel whether it is enforced, sets `no_new_privs`,
makes a private namespace, and starts the agent. It fails closed: if the profile is missing or
not enforcing, the agent does not start.

A policy change is validated, compiled and loaded as a whole or not at all, and running
agents get it without a restart. Guarding an agent records the original of everything it
changes, and removing the package puts that back.

```toml
# /etc/harness-guard/policy.toml
[agents.claude-code]
github_token = true
paths = [
  { path = "~/src/", access = "rwx" },
  { path = "~/src/production/", access = "r" },       # look, don't touch
  { path = "~/src/client/secrets/", access = "none" },  # and it can't be renamed out of the way
]
```

## Evidence

A claim about a sandbox is worth as much as the test behind it. CI installs the real package on
a fresh Ubuntu 26.04 machine, puts stand-ins where the vendors' programs go, and attacks the
loaded profiles through the agents' real entry points. Each attack is tried outside the guard
first, where it must succeed, and then inside, where it must be refused. One that fails in both
places proves nothing, so it fails the build.

| | |
| --- | --- |
| [Kernel tests](tests/kernel) (over 300) | every row of the [threat model](docs/threat-model.md) that says "tested", for every agent it applies to; policy changes that reach running agents; what status says when a part of the protection is missing |
| [Unit tests](tests/unit) (over 500) | the compiler against a second, independent model of how AppArmor reads rules, on hundreds of generated policies; guarding an agent undone after a failure at each step, and a failed release finished by the next one |
| Package | built twice with the same bytes, then checked with lintian |

The threat model also lists what is *not* tested, and a unit test keeps it honest: a row can't
say "tested" without naming a test that exists.

What this turned up:

- **sudo started inside every guard.** Ubuntu 26.04 moved it to another path, and the rule for
  the old one never matched. The second layer, `no_new_privs`, was all that made it harmless.
- **A folder with access `none` could be renamed, and read under its new name.** AppArmor goes by
  paths, so the compiler now also protects the folders above it ([decision 3](docs/decisions/0003-narrowing-access.md)).
- **Status said "guarded" after an installation that stopped halfway.** Guarding is now all or nothing.
- **The check compared two files on disk and called that "loaded".** It now asks the kernel for
  the hash of what it enforces ([decision 5](docs/decisions/0005-attestation.md)).

What the guard costs, measured by [`bench.py`](tests/kernel/bench.py) with every build. These are
medians from [one of them](https://github.com/QianQIUlp/harness-guard-kubuntu/actions/runs/51928518869),
and they vary with the machine that CI gets:

| | outside | inside |
| --- | --- | --- |
| Start an agent, once | 0.7 ms | 73 ms |
| Open and close a file | 1.5 µs | 1.8 µs |
| Start a child process | 0.37 ms | 0.35 ms |
| A stricter policy reaches a running agent | | 0.3 s |

## Design decisions

Each one has a page with the alternatives and what the choice costs.

| Question | Decision | Price |
| --- | --- | --- |
| [What confines the agent?](docs/decisions/0001-apparmor.md) | AppArmor around the whole process tree, not a container, bubblewrap or Landlock: it covers D-Bus and sockets, and rules can change while the agent runs | tied to Ubuntu; rules go by path |
| [How does one guarded agent start another?](docs/decisions/0002-handoff.md) | a service outside the guards that asks the kernel who is calling | one thing outside that an agent can drive |
| [What does an exception inside a granted folder mean?](docs/decisions/0003-narrowing-access.md) | the longest path decides, and the folders above it can't be renamed | nothing below an exception can be granted again |
| [May only some agents be guarded?](docs/decisions/0004-partial-guarding.md) | yes, with a warning that names the gap | the gap stays until both are guarded |
| [How do you know that it is on?](docs/decisions/0005-attestation.md) | compile again and compare hashes with the kernel, no root needed | depends on the parser's output format |

## What it does not do

It does not filter the network, protect against kernel exploits, or make code that an agent
writes in your work area safe to run outside the guard. The threat model has the full list:
[accepted limits](docs/threat-model.md#accepted-limits) with their reasons, and
[open points](docs/threat-model.md#open-points). For a project you don't trust at all, use a
virtual machine.

## Use

Kubuntu 26.04 (KDE on Wayland). Quit the agents first.

```bash
./install.sh             # build the package as you, then sudo apt install it
tools/check.sh           # check the guards on this machine
./install.sh uninstall   # release every agent and remove the package
```

A release's `.deb` installs the same way: `sudo apt install ./harness-guard_*_all.deb`.
Everything else is in the [reference](docs/reference.md): what is installed where, the console,
the policy format, updates, and how each agent is handled.

## Repository

| | |
| --- | --- |
| [`apparmor/`](apparmor) | the profiles: one per agent, shared rules in `abstractions/` |
| [`bin/`](bin) | launcher, policy compiler, setup with receipts, hand-off service |
| [`agents/`](agents) | how each agent is started, as data |
| [`console/`](console) | desktop console (PyQt6, Qt Quick) for state, refusals and policy |
| [`tests/unit/`](tests/unit) | no root needed: `python3 -m pytest` |
| [`tests/kernel/`](tests/kernel) | attacks on the real profiles; disposable machines only |
| [`site/`](site) | the website: static files, no build step ([how it is deployed](docs/website.md)) |
| [`docs/`](docs) | [threat model](docs/threat-model.md), [decisions](docs/decisions), [reference](docs/reference.md), [console design](docs/console-design.md) |

## Licence

[MIT](LICENSE), except for two files under `apparmor/` with parts adapted from
[roddhjav/apparmor.d](https://github.com/roddhjav/apparmor.d), which are GPL-2.0-only,
and the website's fonts, which are OFL-1.1: see [THIRD_PARTY.md](THIRD_PARTY.md).
