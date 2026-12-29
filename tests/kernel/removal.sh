#!/bin/sh
# Remove the package from a machine that provision.sh or upgrade.sh set up: each stand-in is
# back at its vendor's path, unconfined, and nothing of the guard is left but the settings.
set -eu
fail() { echo "FAILED: $*" >&2; exit 1; }

sudo apt-get remove -y -qq harness-guard
[ "$(readlink "$HOME/.local/bin/claude")" = "$HOME/.local/share/claude/versions/1.0.0" ] || fail "claude is not the vendor's link"
[ "$(readlink /usr/local/bin/antigravity)" = /opt/antigravity/antigravity ] || fail "antigravity is not the vendor's link"
for program in "$HOME/.local/bin/claude" "$HOME/.local/bin/agy" /usr/lib/claude-desktop/claude-desktop /usr/local/bin/antigravity; do
    cmp "$program" /opt/antigravity/antigravity || fail "$program is not the stand-in"
    [ "$("$program" cat /proc/self/attr/current)" = unconfined ] || fail "$program is still confined"
done
[ -z "$(dpkg-divert --list '*claude-desktop*')" ] || fail "the diversion is still there"
[ -z "$(find /var/lib/harness-guard/receipts -name '*.json')" ] || fail "a receipt is left"
if sudo ls /sys/kernel/security/apparmor/policy/profiles |
    grep -E '^(harness-guard|claude-code-guard|claude-desktop-guard|agy-guard|antigravity-guard)'; then
    fail "these profiles are still loaded"
fi
[ -e /etc/harness-guard/policy.toml ] || fail "the owner's policy is gone"
echo "Removed; everything is as it was."
