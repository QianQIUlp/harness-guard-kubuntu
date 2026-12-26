# 0003: Ask the kernel what it enforces, by hash

Accepted, December 2026. Code: `verify()` and `install()` in
[`bin/harness-guard-apply`](../../bin/harness-guard-apply).

## Context

The check said "loaded rules match the policy" after comparing `policy.toml` with the generated
rules, which is two files on disk. The kernel was never asked. The two can differ:

- Somebody edits a profile and does not load it, unloads one, or switches it to complain mode.
- An administrator disabled a profile (`aa-disable`). The parser then skips it and reports success.
- Loading fails after the files are written. `harness-guard-apply` had this gap itself.
- The parser takes a cached policy if it is newer than every file it came from. Files from a
  package are as old as their build, so after an upgrade, a plain `apparmor_parser -r -W` can
  succeed and load the old policy.

## Decision

`harness-guard-apply --verify`, for any user, prints one line per profile, the launcher's
included:

1. Compile the profile from the files on disk, without the cache, to standard output
   (`apparmor_parser -Q -S -K`): an 8-byte header and the binary policy as a zstd frame.
2. Compare the SHA-256 of the unpacked policy with `raw_sha256` in
   `/sys/kernel/security/apparmor/policy/profiles/NAME.N/`, the hash the kernel made of what
   it was given.
3. Compare `mode` with `enforce`. The hash is not enough: a profile whose file says `complain`
   matches its file.
4. Compile `policy.toml`, `owner.toml` and the receipts again, and compare with the generated
   files.

The exit status is 0 for yes, 1 for no and 2 for "cannot tell": the kernel's files are not
readable, there is no hash, or the parser's output has another format. That is also printed as a
failure. An unanswered question must not look like a yes.

Applying a policy is now one step as well. If writing or loading fails, the previous files come
back and are loaded again, and the parser's cache is never read (`-T`).

`zstd` comes from Python 3.14's standard library (`compression.zstd`), so the package depends on
`python3 (>= 3.14)`, which Kubuntu 26.04 has. The `zstd` program would do too, but it is one more
package and one more program that root runs.

## Consequences

- An "ok" covers the whole chain from `policy.toml` to the kernel, with every included file.
- It trusts the parser and the kernel, and says nothing about whether the profiles are any good
  (the attacks in `tests/kernel` do that), or whether the files on disk are the package's
  (`dpkg --verify harness-guard` does that).
- It is one look at one moment. The check and the console repeat it.
- The parser's output format is not a promise. If it changes, the check says "cannot tell" until
  this is adapted.
- If the program is killed between writing and loading, disk and kernel differ. Nothing can put
  that right at that moment, but the next check reports it.

## Alternatives

- **`aa-status`, or the kernel's list of profiles**, give names and modes, not contents, and
  need root.
- **Behaviour only**, which is what the check's probes do: they notice only the open doors they
  try. They stay, because they notice a policy that is loaded and wrong.
- **Record the hash when loading, and compare with that later.** This is cheaper, but notices only
  a change in the kernel. An edited file or a stale cache would pass.
- **Reload the profiles in every check** makes it true instead of finding out, but needs root and
  hides that something was off.
- **Compare the kernel's `raw_data` byte for byte** needs root and tells no more than the hash.

## Evidence

`tests/kernel/test_status.py` finds the equality with shell tools, without this code, and shows
that `--verify` notices a policy loaded from elsewhere, an edited file, complain mode, an unloaded
or disabled profile and a stale cache, and says so when it cannot tell. It also lets a load fail
after two of five profiles, and finds files and kernel as they were.
`tests/unit/test_attestation.py` lets the load fail at every profile, and covers each way of not
being able to tell.
