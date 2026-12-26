# Start one guarded agent from another through a socket

Accepted, October 2026; written down in December. Code:
[`bin/harness-guard-handoff`](../../bin/harness-guard-handoff).

## Context

Claude can use agy as a subagent. agy must then run in its own guard: with Claude's rules it
could not read its login, and with a union of both Claude could read agy's. But a guarded
process can't change into another guard, on purpose: the launcher sets `no_new_privs`, after
which AppArmor only allows a transition that drops permissions.

## Decision

Claude's guards may connect to one user socket. For each connection systemd starts
`harness-guard-handoff` outside every guard, which

- reads the caller's AppArmor label from the kernel (`SO_PEERSEC`), not from the message, and
  requires it to be listed in the target agent's `handoff_from`;
- takes the working directory as a descriptor that the caller opened for reading, so the caller
  can't name a folder it can't read, and checks that the path leads to the same inode outside;
- takes the caller's own stdin, stdout and stderr, and never a terminal, because a terminal
  handle can be typed into;
- checks all of this itself. The launcher checks some of it before it asks, but an agent can
  talk to the socket without the launcher;
- runs the normal launcher, so agy starts exactly as it does from a terminal and fails closed
  the same way;
- returns the exit status, and stops agy when the caller goes away.

## Alternatives

- **An `x` transition in the profile** (`agy Px -> agy-guard`). Needs `no_new_privs` off for
  every process of Claude, which gives up the layer that makes setuid programs harmless.
- **Stacking both guards.** The result is the intersection: agy loses its login and its state.
- **One guard for both.** Each agent could then read and change the other's login and settings.
- **A long-running daemon.** One process holding many sessions, with state to get wrong. A
  process per connection has none, and systemd cleans up after it.

## Consequences

This is the only thing outside the guards that an agent can drive, so it does as little as
possible and is tested against malformed requests, wrong callers and wrong folders. Claude
still chooses agy's prompt: it can ask agy to reveal what agy may read. That is an accepted
limit, listed in the [threat model](../threat-model.md).

## Evidence

[`tests/unit/test_handoff.py`](../../tests/unit/test_handoff.py) sends the real service
malformed requests, wrong callers, folders and terminals, and stops callers midway.
[`tests/kernel/test_confinement.py`](../../tests/kernel/test_confinement.py) shows that agy
started by Claude runs in `agy-guard`.
