# Confine whole agents with AppArmor

Accepted, October 2026; written down in December. Code: [`apparmor/`](../../apparmor),
[`bin/harness-guard`](../../bin/harness-guard).

## Context

A coding agent runs arbitrary code as you: its own tools, shell commands, MCP servers,
hooks, package scripts. Prompt injection means the text it reads can choose that code. The
limits therefore have to hold against everything the agent starts, not just against the
commands it chooses to run in a sandbox. Claude Code's own sandbox covers only shell
commands; its documentation says that hooks and MCP servers run outside it and that it
["isn't a security boundary"](https://code.claude.com/docs/en/sandboxing).

What the owner needs from a boundary on a desktop:

1. It covers every process of the agent, including a GUI app with a tray icon and portals.
2. It covers the ways to ask something else to act: the D-Bus session bus (systemd will run
   any command for you), Docker's socket, the wallet.
3. The rules can change while the agent runs. Nobody restarts a long session to add a folder.
4. The host's toolchains, editors and terminals keep working at their normal paths.
5. The agent can't remove it, and starting an agent without it is hard to do by accident.

## Decision

One AppArmor profile per agent, switched into by a root-owned launcher that refuses to start
the agent when the profile is missing or not enforcing. `no_new_privs`, a private mount
namespace with its own `/dev/pts`, and an allowlisted environment cover what AppArmor does not.

## Alternatives

| | 1 whole agent | 2 D-Bus, sockets | 3 live changes | 4 host paths | Why it lost |
| --- | --- | --- | --- | --- | --- |
| **AppArmor** | yes | yes, D-Bus by path, interface and method | yes, a reload applies to running processes | yes | chosen |
| Landlock | yes | no D-Bus; UNIX sockets by path only from ABI 9, and Ubuntu 26.04's kernel 7.0 has ABI 8 | no, a process can only add restrictions to itself | yes | fails 2 and 3 |
| bubblewrap | yes | only by leaving sockets out or adding a filtering D-Bus proxy | no, mounts are fixed at start | needs a hand-built view of the host | fails 3; the desktop apps need sockets that are all-or-nothing |
| Container | awkward for GUI apps | same as bubblewrap | no | no, a second toolchain | fails 3 and 4 |
| Virtual machine | yes | yes, nothing is shared | shared folders only | no | the strongest boundary, and the right one for untrusted projects; fails 4 for daily desktop work |
| Separate user | yes | mostly | file permissions | shared files need ACLs everywhere | GUI, audio and portals belong to the logged-in user |

## Consequences

- **Rules are about paths, not files.** A renamed folder has different rules. That is a real
  class of bypass, and [another decision](0003-narrowing-access.md) deals with it.
- **It is tied to Ubuntu.** D-Bus mediation needs a D-Bus daemon and kernel with AppArmor
  support, and the profiles use ABI 5.0. Other distributions are out of scope.
- **It needs root to install and to change.** That is also what keeps the agent from changing it.
- **The kernel is the boundary.** A kernel exploit ends it; only a virtual machine would not.
- **The network is not filtered.** AppArmor can't tell hosts apart, and an agent needs its
  API, GitHub and package registries. Reading is what the guard limits.
- Landlock would add a second, independent layer on file access. It stacks with AppArmor, so
  it can come later without changing this decision.

What it costs is measured in CI by [`tests/kernel/bench.py`](../../tests/kernel/bench.py).
