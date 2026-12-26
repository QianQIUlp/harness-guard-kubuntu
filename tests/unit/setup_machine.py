"""A Kubuntu machine for bin/harness-guard-setup that needs no root and changes nothing real.

Files are real, below a temporary folder. What only root may do is emulated and remembered
in `state`: owners, the immutable flag (which, as in the kernel, makes changes to the file
fail), dpkg diversions, systemd units, device ACLs, kernel modules and profile reloads.
"""
import contextlib
import hashlib
import io
import os
import subprocess
import sys
import tomllib
import types
from dataclasses import asdict, dataclass, field
from pathlib import Path

AGENTS = ('agy', 'antigravity', 'claude-code', 'claude-desktop')
AGY = b'ELF agy' * 1000


@dataclass
class State:
    owners: dict = field(default_factory=dict)      # path -> [uid, gid], where not the tester's
    immutable: list = field(default_factory=list)
    diversions: dict = field(default_factory=dict)
    acl: dict = field(default_factory=dict)         # path -> named entries and the mask
    modules: list = field(default_factory=list)
    enabled: list = field(default_factory=list)     # units
    started: list = field(default_factory=list)


class RootOs:
    """What the program sees as `os`: the real one, except where it needs root."""

    def __init__(self, machine):
        self._machine = machine

    def __getattr__(self, name):
        return getattr(os, name)

    def _change(self, *paths):
        if frozen := [p for p in map(str, paths) if p in self._machine.state.immutable]:
            raise PermissionError(1, 'Operation not permitted', frozen[0])
        self._machine.change()

    def geteuid(self):
        return 0

    def lstat(self, path):
        st = os.lstat(path)
        uid, gid = self._machine.state.owners.get(str(path), (st.st_uid, st.st_gid))
        fields = {k: getattr(st, k) for k in dir(st) if k.startswith('st_')}
        return types.SimpleNamespace(**{**fields, 'st_uid': uid, 'st_gid': gid})

    def chown(self, path, uid, gid, follow_symlinks=True):
        self._change(path)
        self._machine.state.owners[str(path)] = [uid, gid]

    def fchown(self, fd, uid, gid):
        self.chown(os.readlink(f'/proc/self/fd/{fd}'), uid, gid)

    def fchmod(self, fd, mode):
        self._change()
        os.fchmod(fd, mode)

    def utime(self, path, **kwargs):
        self._change(path)
        os.utime(path, **kwargs)

    def mkdir(self, path, mode):
        self._change()
        os.mkdir(path, mode)
        self._machine.state.owners[str(path)] = [0, 0]

    def symlink(self, target, path):
        self._change()
        os.symlink(target, path)
        self._machine.state.owners[str(path)] = [0, 0]

    def rmdir(self, path):
        self._change()
        os.rmdir(path)
        self._machine.state.owners.pop(str(path), None)

    def unlink(self, path):
        self._change(path)
        os.unlink(path)
        self._machine.state.owners.pop(str(path), None)

    def replace(self, source, target):
        self._change(source, target)
        self._machine.move(source, target)

    rename = replace


class SetupMachine:
    """All four agents installed, none guarded."""

    def __init__(self, machine):
        self.root, self.home = machine.root, machine.home
        self.state = State()
        self.reloads = []  # receipts present at each reload of the profiles
        self.running = []  # profiles of running agents
        self.changes = 0        # made by the program so far
        self.interrupt = None   # called with that number before each change; may raise OSError
        self.has_vsock = True   # the kernel has the vhost_vsock module
        self.receipts = self.root / 'var/lib/harness-guard/receipts'
        self.released = self.root / 'var/lib/harness-guard/released'

        self.versions = self.home / '.local/share/claude/versions'
        self.claude = self.home / '.local/bin/claude'
        self.claude_bin = self.home / '.local/state/claude/guard-bin'
        self.agy = self.home / '.local/bin/agy'
        self.agy_real = self.home / '.local/state/agy/guard-bin/agy'
        self.menu = self.home / '.local/share/applications/antigravity.desktop'
        self.desktop = self.root / 'usr/lib/claude-desktop/claude-desktop'
        self.app = self.root / 'opt/antigravity/antigravity'
        self.app_entry = self.root / 'usr/local/bin/antigravity'

        self.file(self.versions / '2.1.291', b'ELF claude', 0o755)
        self.file(self.versions / '2.1.300', b'ELF claude new', 0o755)
        self.link(self.claude, self.versions / '2.1.291')
        self.file(self.agy, AGY, 0o755)
        (self.home / '.local/state/claude').mkdir(mode=0o700, parents=True)
        self.file(self.menu, f'Name=Antigravity\nName[zh]=反重力\nExec={self.app} %U\n'.encode(), 0o600)
        os.utime(self.menu, ns=(10**18, 10**18))
        self.file(self.desktop, b'ELF desktop', 0o755)
        self.file(self.app, b'ELF app', 0o755)
        self.link(self.app_entry, '/opt/antigravity/antigravity')
        for folder in ('etc/modules-load.d', 'etc/udev/rules.d'):
            (self.root / folder).mkdir(parents=True)
        self.file(self.root / 'dev/vhost-vsock', b'', 0o600)

        self.setup = setup = machine.load('harness-guard-setup')
        setup.VAR, setup.RECEIPTS, setup.RELEASED = self.receipts.parent, self.receipts, self.released
        setup.TUNABLES = self.root / 'var/tunables'  # in var, which snapshot() leaves out
        self.apply = machine.load('harness-guard-apply')
        self.apply.RECEIPTS = self.receipts
        for name in ('DESKTOP', 'APP', 'APP_ENTRY', 'VSOCK', 'VSOCK_MODULE', 'VSOCK_RULE'):
            setattr(setup, name, str(self.root) + getattr(setup, name))
        setup.os = RootOs(self)
        setup.subprocess = types.SimpleNamespace(run=self.command)
        setup.module_loaded = lambda name: name in self.state.modules
        setup.running = lambda profile: profile in self.running

    def file(self, path, data, mode=0o644):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        path.chmod(mode)

    def link(self, path, target):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.symlink_to(target)

    def move(self, source, target):
        os.replace(source, target)
        self.state.owners.pop(str(target), None)
        if owner := self.state.owners.pop(str(source), None):
            self.state.owners[str(target)] = owner

    def change(self):
        self.changes += 1
        if self.interrupt:
            self.interrupt(self.changes)

    def forwarder(self, agent):
        return f'#!/bin/sh\nexec /usr/libexec/harness-guard/launcher {agent} "$@"\n'.encode()

    def cli(self, *args):
        """Run the program as root: its exit status and everything it printed."""
        output, argv = io.StringIO(), sys.argv
        sys.argv = ['harness-guard-setup', *args]
        try:
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
                try:
                    status = self.setup.main()
                except (OSError, self.setup.SetupError) as error:  # as its last lines do
                    status = 1
                    print(f'harness-guard-setup: {error}')
        finally:
            sys.argv = argv
        return status, output.getvalue()

    def snapshot(self, times=True):
        """Everything guarding may touch, to compare before and after."""
        out = {}
        for folder, folders, files in os.walk(self.root):
            if folder == str(self.root):
                folders.remove('var') if 'var' in folders else None
            for path in (os.path.join(folder, name) for name in folders + files):
                st = self.setup.os.lstat(path)
                about = (oct(st.st_mode), st.st_uid, st.st_gid)
                time = st.st_mtime_ns if times else None
                if os.path.islink(path):
                    out[path] = (*about, os.readlink(path), time)
                elif os.path.isdir(path):
                    out[path] = about
                else:
                    out[path] = (*about, hashlib.sha256(Path(path).read_bytes()).hexdigest(), time)
        return out, {**asdict(self.state), 'owners': None, 'immutable': sorted(self.state.immutable)}

    def missing_execs(self):
        """What agents/*.toml make the launcher run, seen through each private view, must exist."""
        def real(path):
            return str(self.home) + path[1:] if path.startswith('~') else str(self.root) + path

        missing = []
        for agent in AGENTS:
            spec = tomllib.loads((self.setup.ETC / f'agents/{agent}.toml').read_text())
            path = spec['exec']
            for source, target in spec.get('binds', []):
                if path.startswith(target + '/'):
                    path = source + path[len(target):]
            latest = spec.get('latest')  # the launcher links the newest version on the first run
            if not os.access(real(path), os.X_OK) and not (
                    latest and latest['link'] == path and os.listdir(real(latest['versions']))):
                missing.append(real(path))
        return missing

    def command(self, command, **_):
        """subprocess.run() for the tools the program uses."""
        try:
            output, status = self.tool(os.path.basename(command[0]), list(command[1:])) or ('', 0)
        except OSError as error:
            return subprocess.CompletedProcess(command, 1, '', str(error))
        return subprocess.CompletedProcess(command, status, output, '')

    def tool(self, name, args):
        state, path = self.state, args[-1] if args else ''
        if name == 'lsattr':
            return ('----i---- ' if path in state.immutable else '--------- ') + path, 0
        if name == 'dpkg-query':
            return '0.7.1', 0
        if name == 'getfacl':
            return '\n'.join(state.acl.get(path, [])), 0
        if name == 'dpkg-divert' and args[0] == '--truename':
            return state.diversions.get(path, path), 0
        if name == 'systemctl' and 'is-enabled' in args:
            return ('enabled', 0) if path in state.enabled else ('disabled', 1)
        if name == 'runuser' and 'is-active' in args:
            return ('active', 0) if path in state.started else ('inactive', 3)

        self.change()
        if name == 'chattr':
            if (args[0] == '+i') != (path in state.immutable):
                (state.immutable.append if args[0] == '+i' else state.immutable.remove)(path)
        elif name == 'dpkg-divert' and '--add' in args:
            state.diversions[path] = args[args.index('--divert') + 1]
            self.move(path, state.diversions[path])
        elif name == 'dpkg-divert' and '--remove' in args:
            self.move(state.diversions.pop(path), path)
        elif name == 'systemctl':
            if ('enable' in args) != (path in state.enabled):
                (state.enabled.append if 'enable' in args else state.enabled.remove)(path)
        elif name == 'runuser':
            if 'start' in args and path not in state.started:
                state.started.append(path)
            elif 'stop' in args and path in state.started:
                state.started.remove(path)
        elif name == 'setfacl' and not os.path.exists(path):
            return f'setfacl: {path}: No such file or directory\n', 1
        elif name == 'setfacl' and args[0] == '-m':
            state.acl[path] = [f'user:{args[1].split(":")[1]}:rw-', 'mask::rw-']  # it adds the mask by itself
        elif name == 'setfacl' and args[0] == '-x':
            entry = f'user:{args[1].split(":")[1]}:'
            state.acl[path] = [e for e in state.acl.get(path, []) if not e.startswith(entry)]
        elif name == 'setfacl' and args[0] == '-b':
            state.acl.pop(path, None)
        elif name == 'modprobe' and not self.has_vsock:
            return f'modprobe: FATAL: Module {path} not found in directory /lib/modules/7.0.0\n', 1
        elif name == 'modprobe':
            if ('-r' not in args) != (path in state.modules):
                (state.modules.remove if '-r' in args else state.modules.append)(path)
        elif name == 'harness-guard-apply':
            self.reloads.append(sorted(p.stem for p in self.receipts.glob('*.json')))
            self.setup.TUNABLES.write_text(self.apply.tunables_text())
        else:
            raise AssertionError(f'unexpected command: {name} {args}')
        return None
