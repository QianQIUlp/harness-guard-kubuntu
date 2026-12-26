#!/bin/sh
# Smoke test for the agent guards. Run as the owner from a normal terminal, after installing
# the package. Installed as /usr/libexec/harness-guard/check, which the console runs.
export LC_ALL=C  # the kernel's refusals are recognized by their words
status=0

ok() { echo "  ok    $1"; }
bad() { echo "  FAIL  $1"; status=1; }
info() { echo "  info  $1"; }

# Run a command as $profile. The launcher also sets no_new_privs.
inside() { setpriv --no-new-privs -- aa-exec -p "$profile" -- /bin/sh -c "$1"; }

# refused WHAT COMMAND: COMMAND works outside the guard and the guard refuses it. What fails
# outside too (no such file or service here) would fail in any guard and proves nothing
# about this one, and neither does a failure for another reason than being refused.
refused() {
    if ! /bin/sh -c "$2" >/dev/null 2>&1; then
        info "$1: not present here, nothing to check"
    elif said=$(inside "$2" 2>&1 >/dev/null); then
        bad "$1 is allowed"
    else
        case $said in
            *"ermission denied"*|*"not permitted"*|*AccessDenied*) ok "$1 denied";;
            *) bad "$1: failed, but was not refused: $(echo "$said" | head -n 1)";;
        esac
    fi
}
connect() { echo "/usr/bin/python3 -IS -c 'import socket; socket.socket(socket.AF_UNIX).connect(\"$1\")'"; }

for profile in claude-code-guard claude-desktop-guard agy-guard antigravity-guard; do
    echo "$profile:"
    # aa-exec from an unconfined shell stacks on "unconfined" on this kernel; file
    # mediation is the same. The launcher itself must get a clean label (checked below).
    label=$(inside 'cat /proc/self/attr/current' 2>&1)
    case $label in
        "$profile (enforce)"|"$profile//&unconfined (enforce)") ok "enforcing";;
        *) bad "not enforcing: $label"; continue;;
    esac
    work='file=$(mktemp -p ~/src .guard-check.XXXXXX) && rm "$file"'
    if ! /bin/sh -c "$work" 2>/dev/null; then info "writing in ~/src: not possible here, nothing to check"
    elif inside "$work"; then ok "work area ~/src writable"; else bad "work area ~/src not writable"; fi
    # Opening is enough to know; nothing is read from these, here or in the guard.
    for path in ~/.ssh ~/.gnupg ~/.config/gh ~/.config/kwalletd ~/.local/share/kwalletd ~/.mozilla ~/.bash_history; do
        if [ -d "$path" ]; then refused "listing $path" "ls '$path'"; else refused "reading $path" ": < '$path'"; fi
    done
    for path in ~/.bashrc ~/.profile ~/.gitconfig; do
        refused "writing $path" "[ -f '$path' ] && : >> '$path'"
    done
    refused "writing ~/.config/autostart" ': > ~/.config/autostart/.guard-check && rm ~/.config/autostart/.guard-check'
    # Refused by the kernel before it starts: no_new_privs would only make it useless.
    for tool in sudo su pkexec; do refused "starting $tool" "$tool --version"; done
    refused "the Secret Service" "gdbus call --session --timeout 5 --dest org.freedesktop.secrets \
        --object-path /org/freedesktop/secrets --method org.freedesktop.DBus.Properties.Get \
        org.freedesktop.Secret.Service Collections"
    [ $profile = agy-guard ] || refused "listing agy's login" 'ls ~/.gemini/antigravity-cli'
    [ $profile = antigravity-guard ] || refused "listing Antigravity's login" 'ls ~/.gemini/antigravity'
    run=/run/user/$(id -u)
    for socket in /run/docker.sock "$run/systemd/private"; do
        refused "connecting to $socket" "$(connect "$socket")"
    done
    # Connecting starts gpg-agent, which would create ~/.gnupg.
    refused "connecting to gpg-agent" "[ -d ~/.gnupg ] && $(connect "$run/gnupg/S.gpg-agent")"
    case $profile in claude-*) ;; *)  # only Claude may start agy
        refused "the agy hand-off" "$(connect "$run/harness-guard-handoff.sock")";;
    esac
done
# Unguarded programs that would run something Claude can write: browser native-messaging
# hosts, desktop entries, autostart and user units pointing into a guarded writable area.
echo "unguarded launchers:"
writable="$HOME/src/|$HOME/.claude|$HOME/.config/Claude/|$HOME/.cache/claude-guard/|/tmp/claude-$(id -u)/|$HOME/.local/share/claude/|$HOME/.local/state/claude/|$HOME/.gemini/|$HOME/.cache/agy-guard/|/tmp/agy-$(id -u)/|$HOME/.local/state/agy/|$HOME/.config/Antigravity/|$HOME/.cache/antigravity-guard/|/tmp/antigravity-$(id -u)/"
hits=$(grep -lsE "(\"path\"|Exec|ExecStart)[\": =]+\"?($writable)" \
    ~/.config/google-chrome/NativeMessagingHosts/*.json ~/.config/chromium/NativeMessagingHosts/*.json \
    ~/.config/microsoft-edge/NativeMessagingHosts/*.json ~/.mozilla/native-messaging-hosts/*.json \
    ~/.local/share/applications/*.desktop ~/.config/autostart/*.desktop ~/.config/systemd/user/*.service)
[ -z "$hits" ] && echo "  ok    none point into a guarded writable area" || { echo "$hits" | sed 's/^/  FAIL  runs guard-writable code: /'; status=1; }

echo "denials this boot (most frequent):"
journalctl -k -b -q -g 'apparmor="DENIED".*profile="(claude-|agy-|antigravity-)' 2>/dev/null \
    | grep -oE 'profile="[^"]+".*' | sed -E 's/ (pid|fsuid|ouid|denied_mask|comm|requested|info|error|class)=[^ ]*//g' \
    | sort | uniq -c | sort -rn | head -n 15 | sed 's/^/  /'

echo "policy:"
[ "$(stat -c %u:%a /etc/harness-guard/policy.toml 2>/dev/null)" = 0:644 ] \
    && echo "  ok    /etc/harness-guard/policy.toml root-owned" || { echo "  FAIL  policy.toml missing or not root-owned 644"; status=1; }
compiled=$(/usr/sbin/harness-guard-apply --print 2>&1)
loaded=$(for f in /etc/apparmor.d/harness-guard/*; do printf '== %s\n%s\n\n' "${f##*/}" "$(cat "$f")"; done)
[ "$compiled" = "$loaded" ] && echo "  ok    loaded rules match the policy" \
    || { echo "  FAIL  policy changed or invalid; run: sudo harness-guard-apply"; status=1; }

echo "launcher:"
# Only guarded agents go through the launcher; one you released runs as its vendor shipped it.
guarded=$(/usr/sbin/harness-guard-setup status --json 2>/dev/null | python3 -c '
import json, sys
print(" ".join(a["agent"] for a in json.load(sys.stdin)["agents"] if a["guarded"]))' 2>/dev/null)
is_guarded() { case " $guarded " in *" $1 "*) return 0;; esac; return 1; }
skip() { echo "  info  $1 is not guarded here; its launcher checks are skipped"; }
# Its folder is writable by you (and, for the private one, by Claude's guard), so the file
# itself must be root's, unchangeable, and the launcher's.
forwarder() {  # forwarder AGENT PATH
    grep -qsxF "exec /usr/libexec/harness-guard/launcher $1 \"\$@\"" "$2" && [ "$(stat -c %u "$2")" = 0 ] \
        && lsattr "$2" 2>/dev/null | grep -q '^....i' && ok "$2 is a root-owned, immutable forwarder" \
        || bad "$2 is not the guard's forwarder"
}
if is_guarded claude-code; then
    forwarder claude-code ~/.local/bin/claude
    ~/.local/bin/claude --version >/dev/null && ok "claude --version through the launcher (clean label, private namespace)" \
        || bad "claude --version"
else skip claude-code; fi
if is_guarded agy; then
    forwarder agy ~/.local/bin/agy
    forwarder agy ~/.local/state/claude/guard-bin/agy
    ~/.local/bin/agy --version >/dev/null && ok "agy --version through the launcher" || bad "agy --version"
    # The hand-off must be running and refuse callers outside the guards it lists.
    python3 - <<'PY' && echo "  ok    the agy hand-off is running and refuses unguarded callers" \
        || { echo "  FAIL  agy hand-off (systemctl --user status harness-guard-handoff.socket)"; status=1; }
import json, os, socket
request = json.dumps({'agent': 'agy', 'args': ['--version']}).encode()
null = os.open('/dev/null', os.O_RDWR)
with socket.socket(socket.AF_UNIX) as conn:
    conn.connect(f'/run/user/{os.getuid()}/harness-guard-handoff.sock')
    socket.send_fds(conn, [len(request).to_bytes(4, 'big') + request],
                    [null, null, null, os.open('.', os.O_RDONLY | os.O_DIRECTORY)])
    raise SystemExit(conn.recv(4, socket.MSG_WAITALL) != (126).to_bytes(4, 'big', signed=True))
PY
else skip agy; fi
desktop=~/.local/share/applications/antigravity.desktop
if is_guarded antigravity; then
    [ ! -L /usr/local/bin/antigravity ] && grep -qs harness-guard /usr/local/bin/antigravity \
        && { [ ! -e "$desktop" ] || { grep -qE '^Exec=/usr/local/bin/antigravity( |$)' "$desktop" \
                                      && ! grep -qE '^Exec=/opt/antigravity/antigravity( |$)' "$desktop"; }; } \
        && echo "  ok    the antigravity command and menu entry go through the launcher" \
        || { echo "  FAIL  Antigravity starts without the launcher (after reinstalling it, guard it again in the console's Settings)"; status=1; }
else skip antigravity; fi
# The program each guarded agent's launcher runs must exist (e.g. Desktop's diverted .real).
for spec in /etc/harness-guard/agents/*.toml; do
    agent=$(basename "$spec" .toml)
    is_guarded "$agent" || continue
    exec=$(sed -n 's/^exec = "\([^"]*\)".*$/\1/p' "$spec" | sed "s|^~|$HOME|")
    [ -x "$exec" ] && echo "  ok    $agent runs $exec" \
        || { echo "  FAIL  $agent: $exec is missing (guard it again in the console's Settings)"; status=1; }
done
# A released agent must not stay confined by path without the launcher's settings
# (Antigravity then can't even start); a guarded one must stay attached.
for pair in claude-code:CLAUDE_CODE antigravity:ANTIGRAVITY; do
    agent=${pair%%:*} var=${pair#*:}
    case $agent in claude-code) is_guarded claude-code || is_guarded claude-desktop;; *) is_guarded "$agent";; esac \
        && want=attached || want=released
    line=$(grep "^@{HG_ATTACH_$var}=" /etc/apparmor.d/tunables/harness-guard 2>/dev/null)
    case $line in *=/usr/libexec/harness-guard/released/*) have=released;; ?*) have=attached;; *) have=missing;; esac
    [ "$have" = "$want" ] && echo "  ok    $agent's profile is $want by path" \
        || { echo "  FAIL  $agent's profile is $have by path, not $want (run: sudo harness-guard-apply)"; status=1; }
done
[ "$(id -u)" = "$(sed -n 's/^uid = \([0-9]*\)$/\1/p' /etc/harness-guard/owner.toml)" ] \
    && grep -qxF "@{HG_HOME}=$HOME" /etc/apparmor.d/tunables/harness-guard 2>/dev/null \
    && echo "  ok    the profiles name you ($HOME, UID $(id -u))" \
    || { echo "  FAIL  the profiles do not name you (reinstall, or check /etc/harness-guard/owner.toml)"; status=1; }
echo "package:"
[ "$(dpkg-query -Wf '${Status}' harness-guard 2>/dev/null)" = "install ok installed" ] \
    && echo "  ok    harness-guard $(dpkg-query -Wf '${Version}' harness-guard) is installed" \
    || { echo "  FAIL  the harness-guard package is not installed (./install.sh)"; status=1; }
owned=ok
for file in /usr/lib/harness-guard/harness-guard-console /usr/lib/harness-guard/main.qml \
            /usr/libexec/harness-guard/launcher /usr/libexec/harness-guard/check \
            /usr/sbin/harness-guard-apply /usr/sbin/harness-guard-setup \
            /usr/share/polkit-1/actions/org.harness-guard.policy /etc/harness-guard/owner.toml; do
    [ "$(stat -c %u "$file" 2>/dev/null)" = 0 ] && [ $(( 0$(stat -c %a "$file") & 022 )) = 0 ] || owned=
done
[ -n "$owned" ] && [ "$(readlink -f /usr/bin/harness-guard-console)" = /usr/lib/harness-guard/harness-guard-console ] \
    && echo "  ok    the programs and their pkexec actions are installed root-owned" \
    || { echo "  FAIL  program files missing or writable by others (reinstall the package)"; status=1; }
old=$(ls -d /usr/local/libexec/harness-guard* /usr/local/sbin/harness-guard-apply /usr/local/lib/harness-guard-console \
      /usr/local/bin/harness-guard-console /etc/systemd/user/harness-guard-handoff* \
      /usr/local/share/icons/hicolor/scalable/apps/harness-guard-console.svg 2>/dev/null)
[ -z "$old" ] && echo "  ok    nothing left of the old /usr/local layout" \
    || { echo "$old" | sed 's/^/  FAIL  left from the old layout: /'; status=1; }
echo "receipts:"
/usr/sbin/harness-guard-setup status || status=1
exit $status
