# 0002: Guarding only some agents is allowed, and never silent

Accepted, December 2026. Code: `survey()` in [`bin/harness-guard-setup`](../../bin/harness-guard-setup),
`shares` in [`agents/*.toml`](../../agents).

## Context

Each agent is guarded or released on its own, but some of them read the same settings:

- Claude Code and Claude Desktop (which runs Claude Code sessions) share `~/.claude`, with hooks,
  plugins and skills, and `~/.claude.json`, with MCP servers.
- The Antigravity app and agy share `~/.gemini/config`, with MCP servers, plugins and skills.

What is set up there gets run, and each guard has to let its agent write there. So when one of a
pair is guarded and the other is not, the guarded agent can leave a hook or an MCP server that
the other one starts outside every guard. The guard still holds for its own agent, but it no
longer keeps that agent's code inside. Status said "ok" and "released by you" to this.

## Decision

Partial guarding stays the owner's choice, and is reported wherever the state is: `guard`,
`release`, `status`, the check and the console's Settings print a `warn` line that names the two
agents and the folder. It is not a failure and leaves the exit status 0, because the owner chose
it, and a check that always fails is one nobody reads.

`shares` in an agent's spec names the folder. Agents with the same value belong together, so a new
agent needs no code. No warning is printed for an unguarded agent whose program is confined by its
path anyway: while Desktop is guarded, `claude-code-guard` stays attached to
`~/.local/share/claude/versions/*`, so a released `claude` runs its hooks inside. The other way
round there is a gap: Desktop keeps its own copy of the CLI in `~/.config/Claude`, which has no
profile of its own.

## Consequences

- The gap itself stays open. Closing it takes `harness-guard-setup guard` for the other agent.
- Only agents known here are compared. Another program that reads `~/.claude`, such as an
  editor extension with its own copy of Claude Code, has the same gap and no warning.
- The console shows a warning in ink with a hollow dot. Red stays for what failed.

## Alternatives

- **Deny the guarded agent writes to the shared settings.** This is the only one that would close
  the gap. But `~/.claude.json` holds the MCP servers and also what the agent changes all the
  time (projects, trust, counters) in one file, and AppArmor decides per file. Saving a
  permission rule writes `settings.json`, the file that holds the hooks. Installing a plugin or a
  skill would stop working as well. The agent would be safe and broken, and then released.
- **Refuse partial guarding.** Then the owner of a machine where one agent does not work in its
  guard has to release both. One guarded agent and a warning protects more than none.
- **A copy of the settings per agent.** Desktop and the CLI are meant to share sessions, logins
  and permissions. Two copies drift apart, and merging them back means deciding which hooks to
  trust, which is the question we started with.
- **Compare the settings and warn only when they changed.** They change on every run, and telling
  a harmless change from a planted one is not something a script can do.

## Evidence

`tests/kernel/test_status.py`: with Desktop released, the guarded Claude Code writes in
`~/.claude`, and Desktop reads it as `unconfined`; with Claude Code released and Desktop guarded,
`claude` still runs in `claude-code-guard (enforce)`. `tests/unit/test_setup_shared.py`: when the
warning appears and when it must not.
