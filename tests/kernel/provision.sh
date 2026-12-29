#!/bin/sh
# Prepare a disposable machine for tests/kernel: stand-ins for the four vendor programs,
# decoy secrets, then the real package built from this checkout (or the one in HARNESS_GUARD_DEB).
#
#   HARNESS_GUARD_DISPOSABLE=1 tests/kernel/provision.sh
#
# The stand-ins sit at the vendors' own paths and run whatever command they are given, so
# a probe goes through everything a real agent does: the root-owned forwarder, the
# launcher, the profile switch, the private namespace, exec. Never run this on a machine
# you use: it overwrites agents, credentials and shell startup files.
set -eu
[ "${HARNESS_GUARD_DISPOSABLE:-}" = 1 ] || {
    echo "This overwrites agents and credentials in $HOME. Only for a disposable machine:" >&2
    echo "set HARNESS_GUARD_DISPOSABLE=1 there." >&2
    exit 1
}
[ "$(id -u)" != 0 ] || { echo "Run as the user whose agents are guarded, not root." >&2; exit 1; }
cd "$(dirname "$0")/../.."

standin=$(mktemp)
cat > "$standin" <<'EOF'
#!/bin/sh
# Stand-in for a vendor's agent: skip the switches the launcher adds, run the rest.
[ "${1:-}" != --version ] || { echo "1.0.0 (stand-in)"; exit 0; }
while [ "${1#--}" != "${1:-}" ]; do shift; done
exec "$@"
EOF
install -m 755 -D "$standin" "$HOME/.local/share/claude/versions/1.0.0"
mkdir -p "$HOME/.local/bin" "$HOME/src"
ln -sfn "$HOME/.local/share/claude/versions/1.0.0" "$HOME/.local/bin/claude"
install -m 755 "$standin" "$HOME/.local/bin/agy"
sudo install -m 755 -D "$standin" /usr/lib/claude-desktop/claude-desktop
sudo install -m 755 -D "$standin" /opt/antigravity/antigravity
sudo ln -sfn /opt/antigravity/antigravity /usr/local/bin/antigravity
rm "$standin"

# The hand-off is a user socket unit, so the user manager must run without a login.
sudo loginctl enable-linger "$(id -un)"

sudo apt-get update -qq
sudo apt-get install -y -qq --no-install-recommends fakeroot python3-pytest zstd libglib2.0-bin gsettings-desktop-schemas
deb=${HARNESS_GUARD_DEB:-$(tools/build-deb.sh "$(mktemp -d)")}
chmod 755 "$(dirname "$deb")"
sudo apt-get install -y -qq --no-install-recommends "$deb"
/usr/sbin/harness-guard-setup status
