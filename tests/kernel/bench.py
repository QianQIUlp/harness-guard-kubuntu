#!/usr/bin/python3
"""What the guard costs, measured on a machine set up by provision.sh. Prints Markdown.

  HARNESS_GUARD_DISPOSABLE=1 python3 tests/kernel/bench.py

Every number is the same work done outside and inside the guard, alternating, so that a
slow moment of the machine hits both sides. Outside gets the environment that the launcher
gives inside, because starting a program copies it, and that of a CI job is large.
"""
import hashlib
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import NamedTuple

HOME = Path.home()
CLAUDE = f'{HOME}/.local/bin/claude'                       # forwarder, launcher, guard, agent
POLICY = Path('/etc/harness-guard/policy.toml')
APPLY = '/usr/sbin/harness-guard-apply'

FILES = r'''
import os, sys, time
d = sys.argv[1]; n = 20000
t = time.perf_counter()
for i in range(n):
    os.close(os.open(f"{d}/{i % 200}", os.O_RDONLY))
print((time.perf_counter() - t) / n * 1e6)
'''
SPAWN = r'''
import subprocess, time
n = 300
t = time.perf_counter()
for _ in range(n):
    subprocess.run(["/usr/bin/true"])
print((time.perf_counter() - t) / n * 1e3)
'''
WATCH = r'''
import sys, time
path = sys.argv[1]
print("ready", flush=True)
while True:
    try:
        open(path).close()
    except PermissionError:
        print(time.clock_gettime(time.CLOCK_MONOTONIC), flush=True)
        break
    time.sleep(0.001)
'''


class Side(NamedTuple):
    entry: tuple = ()  # not the vendor's path outside: running that directly is confined too
    env: dict | None = None

    def run(self, *command):
        return subprocess.run([*self.entry, *command], env=self.env, check=True, capture_output=True, text=True,
                              cwd=HOME / 'src').stdout


INSIDE = Side((CLAUDE,))


def elapsed(side, *command):
    start = time.perf_counter()
    side.run(*command)
    return (time.perf_counter() - start) * 1e3


def compare(outside, measure, rounds):
    """Median of each side, alternating."""
    a, b = [], []
    for _ in range(rounds):
        a.append(measure(outside))
        b.append(measure(INSIDE))
    return statistics.median(a), statistics.median(b)


def replace(text):
    sha = hashlib.sha256(POLICY.read_bytes()).hexdigest()
    subprocess.run(['sudo', APPLY, '--replace', sha], input=text, text=True, check=True, capture_output=True)


def live_change(rounds=5):
    """Seconds from asking for a stricter policy until a running agent is refused."""
    original, times = POLICY.read_text(), []
    folder = HOME / 'src/bench-live'
    folder.mkdir(exist_ok=True)
    (folder / 'file').write_text('x')
    entry = '  { path = "~/src/bench-live/", access = "none" },\n'
    stricter = original.replace('[agents.claude-code]\ngithub_token = true\npaths = [\n',
                                '[agents.claude-code]\ngithub_token = true\npaths = [\n' + entry)
    assert stricter != original
    for _ in range(rounds):
        watcher = subprocess.Popen([CLAUDE, '/usr/bin/python3', '-c', WATCH, str(folder / 'file')],
                                   stdout=subprocess.PIPE, text=True, cwd=HOME / 'src')
        assert watcher.stdout.readline() == 'ready\n'
        start = time.clock_gettime(time.CLOCK_MONOTONIC)
        replace(stricter)
        times.append(float(watcher.stdout.readline()) - start)
        watcher.wait()
        replace(original)
    return statistics.median(times)


def main():
    if os.environ.get('HARNESS_GUARD_DISPOSABLE') != '1':
        sys.exit('Only on a disposable machine set up by tests/kernel/provision.sh.')
    outside = Side(env=dict(line.split('=', 1) for line in INSIDE.run('/usr/bin/env', '-0').split('\0') if line))
    label = INSIDE.run('/usr/bin/cat', '/proc/self/attr/current').strip()
    plain = outside.run('/usr/bin/cat', '/proc/self/attr/current').strip()
    assert label == 'claude-code-guard (enforce)' and 'guard' not in plain, (label, plain)

    direct, guarded = compare(outside, lambda side: elapsed(side, '/usr/bin/true'), 40)
    with tempfile.TemporaryDirectory(dir=HOME / 'src') as folder:
        for i in range(200):
            Path(folder, str(i)).write_text('x')
        opened = compare(outside, lambda side: float(side.run('/usr/bin/python3', '-c', FILES, folder)), 9)
    spawned = compare(outside, lambda side: float(side.run('/usr/bin/python3', '-c', SPAWN)), 9)
    live = live_change()
    print(f'Kernel {platform.release()}, {os.cpu_count()} CPUs, medians.\n')
    print('| | outside | inside | difference |\n| --- | --- | --- | --- |')
    print(f'| start a program through the entry point | {direct:.1f} ms | {guarded:.1f} ms '
          f'| {guarded - direct:+.0f} ms, once per start |')
    print(f'| open and close a file | {opened[0]:.2f} µs | {opened[1]:.2f} µs | {opened[1] - opened[0]:+.2f} µs |')
    print(f'| start a child process | {spawned[0]:.2f} ms | {spawned[1]:.2f} ms | {spawned[1] - spawned[0]:+.2f} ms |')
    print(f'| stricter policy reaches a running agent | | {live:.2f} s | |')


if __name__ == '__main__':
    main()
