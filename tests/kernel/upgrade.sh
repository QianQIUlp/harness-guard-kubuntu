#!/bin/sh
# Install 0.7.1 with provision.sh, make the choices an owner makes, then install
# the package built from this checkout over it. Only for a disposable machine:
#
#   HARNESS_GUARD_DISPOSABLE=1 tests/kernel/upgrade.sh harness-guard_0.7.1_all.deb
#
# It leaves the machine as provision.sh does, so that tests/kernel can run on it. To start from
# 0.8.0 or later, the step with a policy that only the old release takes needs another entry.
set -eu
old=$(realpath "$1")
cd "$(dirname "$0")/../.."
policy=/etc/harness-guard/policy.toml
receipts=/var/lib/harness-guard/receipts
setup=/usr/sbin/harness-guard-setup

fail() { echo "FAILED: $*" >&2; exit 1; }
installed() { dpkg-query -W -f '${Version} ${db:Status-Status}' harness-guard; }
rules() { sudo cat /sys/kernel/security/apparmor/policy/profiles/*-guard.*/raw_sha256 | sort; }
write_policy() { sudo tee "$policy" > /dev/null; }

mkdir -p "$HOME/.cache" "$HOME/.local/state"  # as on any machine in use; 0.7.1 can't make them
HARNESS_GUARD_DEB="$old" tests/kernel/provision.sh
before=$(installed)
[ "$(find "$receipts" -name '*.json' | wc -l)" = 4 ] || fail "the old release did not guard all four agents"

echo "== The owner's choices: a released agent, and an entry of their own"
sudo "$setup" release agy
sed '/^\[agents\.claude-code\]/,/^]/s|^paths = \[|&\n  { path = "~/Documents/", access = "r" },|' "$policy" > /tmp/mine
cmp -s /tmp/mine "$policy" && fail "the entry was not added"
write_policy < /tmp/mine
sudo /usr/sbin/harness-guard-apply
cat "$policy" /etc/harness-guard/owner.toml > /tmp/choices

echo "== Upgrade"
new=$(tools/build-deb.sh "$(mktemp -d)")
chmod 755 "$(dirname "$new")"
sudo apt-get install -y -qq --no-install-recommends "$new"
echo "$before, now $(installed)"
[ "$(installed)" != "$before" ] || fail "nothing was upgraded"
cat "$policy" /etc/harness-guard/owner.toml | cmp - /tmp/choices || fail "the owner's settings changed"
[ -e /var/lib/harness-guard/released/agy ] && [ ! -e "$receipts/agy.json" ] || fail "agy is no longer released"
[ "$("$HOME/.local/bin/agy" cat /proc/self/attr/current)" = unconfined ] || fail "the released agy is confined"
for agent in claude-code claude-desktop antigravity; do
    grep -Eq '"complete": *true' "$receipts/$agent.json" || fail "$agent was not guarded again"
done
"$HOME/.local/bin/claude" cat "/proc/self/attr/current" | grep -qx 'claude-code-guard (enforce)' || fail "claude is not guarded"
/usr/sbin/harness-guard-apply --verify

echo "== Back, and up again with a policy that only the old release takes"
sudo apt-get install -y -qq --no-install-recommends --allow-downgrades "$old"
sed '/^\[agents\.claude-code\]/,/^]/s|^paths = \[|&\n  { path = "~/.config/myapp/", access = "rw" },|' /tmp/mine > /tmp/refused
write_policy < /tmp/refused
sudo /usr/sbin/harness-guard-apply
loaded=$(rules)
if sudo apt-get install -y -qq --no-install-recommends "$new"; then fail "the policy should have stopped the upgrade"; fi
installed | grep -q ' half-configured$' || fail "after the refusal, the package is: $(installed)"
[ "$(rules)" = "$loaded" ] || fail "the refused upgrade changed the loaded rules"
"$HOME/.local/bin/claude" cat "/proc/self/attr/current" | grep -qx 'claude-code-guard (enforce)' || fail "claude is not guarded"
write_policy < /tmp/mine
sudo dpkg --configure harness-guard
installed | grep -q ' installed$' || fail "after the correction, the package is: $(installed)"
/usr/sbin/harness-guard-apply --verify

echo "== As provision.sh leaves it"
write_policy < /usr/share/harness-guard/policy.toml
sudo /usr/sbin/harness-guard-apply
sudo "$setup" guard agy
"$setup" status
