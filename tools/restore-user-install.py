#!/usr/bin/env python3
"""Restore a user-install backup; never removes gesture/panel configuration."""
import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import time


def process_identity(pid):
    """Return start time and state, treating an exited/zombie process as stopped."""
    try:
        fields = Path('/proc/{0}/stat'.format(pid)).read_text().rsplit(')', 1)[1].split()
        return None if fields[0] == 'Z' else fields[19]
    except FileNotFoundError:
        return None


def stop_daemons(status_directory, installation, timeout=5):
    expected_main = str(installation / 'main.py')
    stopped = set()
    for name in ('evdev-status.json', 'x11-status.json'):
        status = status_directory / name
        try:
            data = json.loads(status.read_text())
            pid = int(data['pid'])
            if pid <= 1 or pid in stopped:
                continue
            start = process_identity(pid)
            if start is None or (data.get('processStart') and data['processStart'] != start):
                continue
            # Older X11 status files have no start time. Verify the executable
            # arguments too, so a stale status cannot terminate a reused PID.
            command = Path('/proc/{0}/cmdline'.format(pid)).read_bytes().split(b'\0')
            args = [os.fsdecode(arg) for arg in command if arg]
            if len(args) < 3 or args[-2:] != [expected_main, '--daemon']:
                continue
            if process_identity(pid) != start:
                continue
            os.kill(pid, signal.SIGTERM)
            deadline = time.monotonic() + timeout
            while process_identity(pid) == start:
                if time.monotonic() >= deadline:
                    raise RuntimeError('Backend did not stop; installation was not changed.')
                time.sleep(0.05)
            stopped.add(pid)
        except (FileNotFoundError, ProcessLookupError):
            continue
        except (ValueError, KeyError, TypeError):
            # The exclusive lock below must still be free before touching files.
            continue


@contextmanager
def daemon_lock(runtime_base):
    path = runtime_base / ('wgestures-{0}.lock'.format(os.getuid()))
    with path.open('a') as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('A backend is still running; installation was not changed.')
        try:
            yield
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def restore(backup):
    backup = backup.resolve()
    paths = [Path(value) for value in json.loads((backup / 'manifest.json').read_text())]
    home = Path.home().resolve()
    installation = home / '.local/lib/crossgestures'
    allowed = {installation, home / '.local/bin/wgestures',
               home / '.local/share/gnome-shell/extensions/wgestures@yingdev.com',
               home / '.local/share/applications/wgestures.desktop',
               home / '.config/autostart/wgestures-autostart.desktop'}
    if any(path not in allowed for path in paths):
        raise RuntimeError('Backup contains non-default install paths; restore these paths manually.')
    binary = home / '.local/bin/wgestures'
    if binary.exists():
        subprocess.run([str(binary), '--disable'], check=False, timeout=15)
    runtime_base = Path(os.environ.get('XDG_RUNTIME_DIR') or '/tmp')
    status_directory = runtime_base / ('wgestures' if os.environ.get('XDG_RUNTIME_DIR')
                                       else 'wgestures-{0}'.format(os.getuid()))
    stop_daemons(status_directory, installation)
    # Also handles missing, malformed or stale status files: never restore over
    # a live backend holding the same lock as CLI startup.
    with daemon_lock(runtime_base):
        for path in paths:
            old = backup / str(path).lstrip('/')
            if path.is_dir() and not path.is_symlink(): shutil.rmtree(path)
            elif path.exists() or path.is_symlink(): path.unlink()
            if old.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                if old.is_dir(): shutil.copytree(old, path)
                else: shutil.copy2(old, path)
    print('Restored user installation. Gesture and panel configuration retained.')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('backup', type=Path)
    args = parser.parse_args()
    try:
        restore(args.backup)
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        parser.exit(1, str(error) + '\n')


if __name__ == '__main__':
    main()
