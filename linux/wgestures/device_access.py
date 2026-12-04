"""Locate the device authorization helper shipped with this installation."""
from __future__ import unicode_literals

import os
from pathlib import Path
import shlex


def device_access_command():
    """Return a command that works outside the source checkout's directory."""
    runtime = Path(__file__).resolve().parents[1]
    roots = [runtime]
    if runtime.name == 'linux':
        roots.append(runtime.parent)
    roots.append(Path('/usr/share/wgestures'))
    for root in roots:
        installer = root / 'tools/install-device-access.sh'
        rule = root / 'packaging/linux/70-crossgestures-input.rules'
        if installer.is_file() and rule.is_file():
            return 'sudo sh ' + shlex.quote(str(installer))
    # A damaged installation still points at the package's documented helper;
    # normal source, user and Debian installations resolve an existing file above.
    return 'sudo sh /usr/share/wgestures/tools/install-device-access.sh'


def installation_keyboard_notice():
    """Check the installing desktop user's real keyboard access on Wayland.

    Never invoke sudo or inspect root's view of the device ACL. A keyboard
    failure does not invalidate an otherwise usable mouse gesture installation.
    """
    session = os.environ.get('XDG_SESSION_TYPE', '').lower()
    if session != 'wayland' and not (session in ('', 'tty', 'unspecified') and
                                      os.environ.get('WAYLAND_DISPLAY')):
        return None
    from .evdev_backend import probe_evdev
    probe = probe_evdev()
    if probe.get('ctrlPanelAvailable'):
        return None
    return probe.get('ctrlPanelError') or (
        '单击 Ctrl 面板不可用：未发现可读取的 Ctrl 键盘。请在桌面终端执行：' +
        device_access_command())
