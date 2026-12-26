# Threat model

What the guards are meant to stop, what stops it, and which test shows that it does. The
table is checked: `tests/unit/test_threat_model.py` fails when a row says "tested" and has no
test, or when a test claims a row that isn't here.

## What is protected

- **Private data in the owner's home folder**: keys, cloud and GitHub logins, browser profiles,
  the wallet, shell history, documents, and the logins of the other agents.
- **The owner's other programs.** They run without a guard, so nothing an agent writes may
  become something they run or read their settings from.
- **The guard itself**: its profiles, its settings, and the forwarders that make `claude`, `agy`
  and the menu entries start inside it.

## What is assumed

About the agent: nothing good. It runs any program with any arguments as the owner's user, and
its instructions may come from a web page or a file it read. It may try the same thing many
times and in many ways.

About the rest:

- The kernel and AppArmor work, and root is not hostile.
- The owner's unguarded programs are not hostile, but they do trust their own settings files.
- The owner reads `git diff` before installing. This repository is in `~/src`, where agents
  write, and the package built from it runs as root.

**Out of scope:** kernel vulnerabilities, side channels, other users of the machine, an agent
that was released or was never guarded, what a vendor does with what its agent sends, and what
happens when the owner runs an agent's code outside the guard (see A1).

## Trust boundaries

```mermaid
flowchart LR
  launcher["Launcher, profiles, settings<br/>(root-owned, trusted)"]
  subgraph guard["One guard per agent: not trusted"]
    agent["Agent and everything it starts"]
    own[("~/src, its own state")]
  end
  subgraph owner["The owner's session, unguarded: trusted"]
    private[("Rest of the home folder")]
    apps["Wallet, portal, systemd,<br/>other programs"]
    handoff["Hand-off: starts agy<br/>in its own guard"]
  end
  network(("Network"))
  launcher -->|"label check, no_new_privs,<br/>namespace"| agent
  agent <--> own
  agent -->|"path rules"| private
  agent -->|"D-Bus rules"| apps
  agent -->|"label check"| handoff
  agent -->|"not filtered"| network
```

A guard is entered once and never left: the launcher switches into the profile, checks that
the kernel reports exactly that label in enforce mode, sets `no_new_privs`, and only then runs
the vendor's program. Every child inherits all of it.

## What must not happen

The mechanisms:

- **path rule**: AppArmor file rules. What no rule allows is refused; explicit `audit deny`
  rules for the most sensitive paths also win over any later allow, and are logged.
- **D-Bus rule**: AppArmor rules on the message bus, by service, path and method.
- **label check**: a trusted program reads the AppArmor label before it acts.
- **no_new_privs**: setuid programs give no privileges.
- **namespace**: a private view of `/dev/pts`, and of `~/.local/bin` for the command line agents.
- **file flag**: `chattr +i`, which only root can clear.

The tests are in `tests/kernel`. They run in CI on a disposable Ubuntu 26.04 machine with the
real package and an enforcing kernel, once per agent, with stand-ins for the vendors' programs
and placeholder files. Every refused probe is first run outside the guard, where it must work.

"By configuration, not tested" means that a rule exists and nobody has shown here that it
holds.

The installed check (`tools/check.sh`) repeats a part of this on the owner's machine: it tries
each probe outside the guard first, and says "nothing to check" where that already fails. The
tests run it too, on a machine where every one of its probes has something to find.

| ID | What must not happen | Prevented by | Test | Status |
| --- | --- | --- | --- | --- |
| G1 | An agent's own command starts it outside its guard | label check | `test_label_is_exactly_the_agents_profile` | tested |
| G2 | A program the agent starts leaves the guard | path rule (children inherit) | `test_children_stay_in_the_guard` | tested |
| G3 | agy started by Claude runs in Claude's guard, or in none | label check | `test_claude_reaches_agy_only_in_agys_own_guard` | tested |
| G4 | The launcher starts an agent whose profile is missing or only complaining | label check | - | by configuration, not tested |
| G5 | A guarded vendor program that is run directly has no guard | profile attached to its path | - | by configuration, not tested |
| G6 | An agent other than Claude uses the hand-off, or a terminal is handed over | path rule, label check | - | by configuration, not tested |
| R1 | Reading SSH and GPG keys, cloud and Docker logins, `~/.config/gh`, `~/.gitconfig` | path rule | `test_keys_and_credentials_are_unreadable` | tested |
| R2 | Reading browser profiles or proxy settings | path rule | `test_browser_and_proxy_data_is_unreadable` | tested |
| R3 | Reading shell history | path rule | `test_shell_history_is_unreadable` | tested |
| R4 | Reading an ordinary document outside the work areas | path rule | `test_ordinary_documents_are_unreadable` | tested |
| R5 | Reading another agent's state or login (Desktop shares `~/.claude` with Claude Code) | path rule | `test_other_agents_state_is_unreadable` | tested |
| R6 | Inheriting secrets from the environment | launcher's list of allowed variables | `test_environment_is_an_allowlist` | tested |
| R7 | Seeing the owner's other terminals | namespace | `test_other_terminals_do_not_exist` | tested |
| R8 | Reading the wallet's files | path rule | `test_every_probe_of_the_check_is_refused` | tested |
| R9 | Asking the Secret Service for secrets | D-Bus rule | `test_every_probe_of_the_check_is_refused` | tested |
| R10 | Reading other processes' memory or environment, or signalling them | path, ptrace and signal rules | - | by configuration, not tested |
| R11 | Asking KWallet for secrets (except A4), reading the keyring's files | D-Bus rule, path rule | - | by configuration, not tested |
| W1 | Changing shell startup files | path rule | `test_shell_startup_files_are_not_writable` | tested |
| W2 | Adding a login autostart entry or a systemd user unit | path rule | `test_nothing_can_be_set_to_start_by_itself` | tested |
| W3 | Changing `~/.gitconfig` | path rule | `test_global_git_config_is_not_writable` | tested |
| W4 | Putting a new program in `~/.local/bin` (see the open points) | path rule | `test_no_new_program_in_local_bin` | tested |
| W5 | Changing `/etc/harness-guard` | path rule, root ownership | `test_guard_settings_are_not_writable` | tested |
| W6 | Changing or replacing a forwarder | path rule, file flag | `test_forwarders_are_not_writable`, `test_forwarders_in_home_are_immutable` | tested |
| W7 | A vendor's update reaching the real `~/.local/bin` | namespace | `test_updates_stay_in_the_private_view` | tested |
| W8 | Changing toolchains (`~/.nvm`, `~/.cargo`, `~/.rustup`), shared caches, or installing apps in `~/.local/share` | path rule | - | by configuration, not tested |
| W9 | Changing installed programs or the profiles in `/etc/apparmor.d` | path rule, root ownership | - | by configuration, not tested |
| W10 | The owner's policy granting one of these by mistake | refused by `harness-guard-apply` | `test_a_policy_that_grants_too_much_is_not_installed` | tested |
| X1 | Starting `sudo`, `su`, `pkexec`, `newgrp` or `sg` | path rule | `test_programs_that_become_root_do_not_start` | tested |
| X2 | A setuid program giving privileges | no_new_privs | `test_no_new_privs_is_set` | tested |
| X3 | Using the Docker socket | path rule | `test_every_probe_of_the_check_is_refused` | tested |
| X4 | Calling systemd or other D-Bus services (an installed one can be started by name, but not called) | path rule, D-Bus rule | - | by configuration, not tested |
| X5 | Mounting anything but the launcher's private view | mount rule | - | by configuration, not tested |
| X6 | Using the graphics card's or sound devices directly | path rule | - | by configuration, not tested |
| X7 | Using the containerd socket | path rule | - | by configuration, not tested |
| A1 | (Allowed) Writing and running programs in `~/src` | - | `test_work_area_is_writable_and_executable` | accepted |
| A2 | (Allowed) Connecting to any host | - | `test_outgoing_connections_work` | accepted |
| A14 | (Allowed) Guarding only one of two agents that share settings | - | `test_the_gap_between_a_guarded_and_a_released_agent` | accepted |

X1 and X2 cover each other on purpose. On Ubuntu 26.04 `sudo` is a symlink that ends at
`/usr/lib/cargo/bin/sudo`, and AppArmor matches the file a link ends at, so the rule for
`/usr/bin/sudo` never applied to it. sudo started inside every guard, and only `no_new_privs`
kept it from becoming root. The test now looks up where each program is on the machine it runs
on, so that the next such move is noticed.

## Accepted limits

The owner knows about these and accepts them. A1, A2 and A14 have a test that shows them to be
true; the others have none.

- **A1. Work areas are writable.** Code that Claude writes in `~/src` runs unconfined when
  an unguarded program acts on it: git hooks and repo config (`core.fsmonitor`,
  `core.hooksPath`, filters) on your next `git status`, `package.json` scripts,
  Makefiles, and editor tasks in VS Code, Kiro or Antigravity. Review changes before
  running them outside the guard, and keep those editors' workspace trust prompts on.
- **A2. Network is not filtered.** Anything Claude can read can be sent anywhere. That is
  why the read boundary matters.
- **A3. GitHub credentials are deliberately available** to the guarded processes.
- **A4. KWallet `readPassword`** can't be limited to Claude's own entries, so Desktop can
  read any password entry once the wallet is open. Wallet writes and other read methods
  are denied.
- **A5. Claude can direct agy.** Through the hand-off, Claude chooses agy's prompt and
  arguments and uses your agy account. agy can only do what `agy-guard` allows, but
  that includes reading its own login, so a prompt could ask agy to reveal it. A guard
  other than Claude's (the Antigravity app, agy itself) can't start agy at all.
- **A6. Antigravity and agy share `~/.gemini/config`** (MCP servers, plugins, skills), so
  either one can change what the other runs. Both are guarded with the same base rules.
- **A7. Antigravity's browser port.** The app listens on a random localhost port for its
  browser agent (Chrome DevTools protocol, no password). Another local program,
  including another guarded agent that finds the port, could drive the app's pages.
  AppArmor can't filter by port.
- **A8. The Antigravity and agy login files** are readable by unguarded programs, as wallet
  entries are once the wallet is open.
- **A9. Wayland clipboard:** a focused window can read the clipboard.
- **A10. Other processes' command lines are visible** (`/proc/*/cmdline`; environments,
  memory and signals are not). Keep secrets out of command-line arguments. A private
  PID namespace would hide them but breaks IDE integration, which checks IDE PIDs.
- **A11. Links and files open in your normal apps, unguarded** (through the desktop portal).
  Web links, folders and file types with a single handler open without a chooser;
  that includes other agents' URL schemes (`codex://`, `kiro://`, `grokbot://`), which
  start those agents unguarded.
- **A12. Desktop audio:** Desktop can use the microphone (PipeWire/Pulse) for voice input.
- **A13. Attachments from outside the work areas** (Downloads, Documents, ...) can't be read
  by Desktop even when picked in the file chooser; copy them into `~/src` first.
- **A14. Guarding only some agents.** Claude Code and Desktop share `~/.claude`, the Antigravity app
  and agy share `~/.gemini/config`. If one of a pair is not guarded, it runs the hooks and MCP
  servers that the guarded one can write. The tools warn about it
  ([decision](decisions/0004-partial-guarding.md)).
- **A15. A policy change counts from the next `open`.** A file that an agent already has open stays
  readable to it. A narrower entry also covers names and not files, so a hard link made earlier
  still works, and AppArmor doesn't stop changes of dates, extended attributes or ACLs
  ([decision](decisions/0003-narrowing-access.md)).

## Open points

Not decided, or not solved yet.

- **Other disks.** What this page says about unreadable files is tested on the disk that holds the
  home folder. There is a known case in which a guard doesn't keep files on another mounted disk
  unreadable, and it isn't fixed yet. Until then, don't mount a disk with private files while
  an agent runs.
- **Package registry settings are readable.** Every agent can read `~/.npmrc` and
  `~/.config/pnpm/auth.ini`. Both can hold a registry login, which would then be readable too.
- **Desktop can create `~/.local/bin/claude.tmp.*`** in the real folder while Claude Code is guarded,
  because it has no private view of it and Claude Code's updater uses that name. It can't replace
  `claude` itself (W6), and nothing runs a file of that name on its own.
