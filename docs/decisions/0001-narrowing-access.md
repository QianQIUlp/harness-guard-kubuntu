# 0001: A narrower entry in the policy decides for its path

Accepted, December 2026. Code: `narrowing()` in [`bin/harness-guard-apply`](../../bin/harness-guard-apply).

## Context

The owner's policy grants folders, and some of them need exceptions:

```toml
{ path = "~/src/", access = "rwx" },
{ path = "~/src/site/keys/", access = "none" },
{ path = "~/src/site/prod/", access = "r" },
```

The compiler turned each entry into rules of its own, and neither exception held.

- **`none` could be undone.** AppArmor goes by names, and checks a rename against the folder
  that moves, not against what is in it. So the denied files got a name no rule denied:

  ```console
  $ cat ~/src/site/keys/id                                # inside the guard
  cat: /home/me/src/site/keys/id: Permission denied
  $ mv ~/src/site ~/src/x && cat ~/src/x/keys/id
  hidden
  ```

- **`r` inside `rwx` did nothing.** AppArmor adds up all allow rules that match, so `prod/`
  stayed writable, and nobody was told.

## Decision

The entry with the longest matching path decides, in whatever order they are listed.

1. What an entry withholds from the entries that contain it is denied (`audit deny`) on it and
   everything below. `none` denies everything, contained or not, because the hand-written
   rules may grant it.
2. Every folder above such an entry gets `audit deny "FOLDER/" w`, up to the home folder or the
   disk. That is the folder itself: it can't be renamed, replaced or removed, but files can
   still be created in it. The policy's own grants are not consulted, since the profiles make
   folders such as `~/.claude/` writable too.
3. Deny beats every allow, so nothing below such an entry can be widened again. Asking for it
   is an error that names both entries.
4. Where the disk itself gives files a second name, no rule can hold, so the compiler refuses
   the entry: on disks that ignore case (FAT, exFAT, casefolded ext4) and, for `none`, in a
   Btrfs subvolume that the agent could take a snapshot of. A `none` folder that is a
   subvolume of its own is fine, because snapshots leave it out.

## Consequences

- A narrower entry can take too much from an agent, even from its own state, but never opens
  anything.
- The agent can't rename, remove or `chmod` a folder above a narrower entry, nor create a
  missing one: no `git clone` into `~/src/site/` if only its `keys/` is listed so far. Work
  inside those folders goes on as before.
- `git add -A` fails on a `none` file until it is in `.gitignore`.
- To give something back below a narrower entry, list its siblings instead. An upgrade stops at
  a policy that already has such an entry, with the old rules still loaded, until it is changed.
- It covers names, not files. A hard link made earlier still works, and so does a file the
  agent already has open: new rules count from the next `open`. Size and dates stay visible,
  and AppArmor doesn't stop a change of dates, extended attributes or ACLs.
- `rw` inside `rwx` only stops running files in place. The agent can copy one and run that.
- Each agent has its own policy, and Claude can start agy, so narrowing only Claude leaves agy
  as a way in.

## Alternatives

- **Rule priorities** (`priority=`, in AppArmor 5) would allow widening again. But an allow of
  higher priority doesn't remove what a lower one grants (tried with `apparmor_parser` 5.0.2),
  so the deny rules and the rename problem stay. Above 0 they would also override the
  `audit deny` rules that protect keys; below 0 the hand-written grants would override the
  owner's `none`. What a rule does would depend on numbers in other files.
- **A pattern that leaves the path out** (`~/src/{[^s]*,s[^i]*,...}/**`) needs no deny, so
  widening would work. But the owner reviews the compiled rules before applying them, and
  nobody can review that. It also takes nothing away from the hand-written rules.
- **Refusing nested entries** is simplest. But an `.env` next to the code is the normal case,
  and its owner would have to move it or do without. It is what point 4 falls back to.
- **Landlock** ties a rule to the folder, not its name, so renaming gains nothing. But its rules
  only add up: a narrower one below a wider one takes nothing away. And a process can only
  restrict itself, while this policy is applied to agents that are already running.

## Evidence

[`tests/kernel/test_policy.py`](../../tests/kernel/test_policy.py) runs the attacks and the
ordinary work in the real guards, each attack first where it must succeed.
[`tests/unit/test_policy_narrowing.py`](../../tests/unit/test_policy_narrowing.py) compares
hundreds of generated policies with a separate model of how AppArmor reads the rules.
