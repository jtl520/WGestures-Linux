#!/bin/sh
# Run once as: sudo ./tools/install-device-access.sh
# The gesture daemon itself must always run as the ordinary desktop user.
set -eu
if [ "$(id -u)" -ne 0 ]; then
    echo 'Run this installer once with sudo; do not run wgestures as root.' >&2
    exit 1
fi
repo_dir=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
if command -v apt-get >/dev/null 2>&1; then
    apt-get install -y python3-evdev acl
else
    python3 -c 'import evdev' || { echo 'Install python3-evdev using your distribution package manager.' >&2; exit 1; }
    command -v setfacl >/dev/null
fi
install -m 0644 "$repo_dir/packaging/linux/70-crossgestures-input.rules" /etc/udev/rules.d/70-crossgestures-input.rules
printf '%s\n' uinput > /etc/modules-load.d/crossgestures-uinput.conf
modprobe uinput
udevadm control --reload-rules
udevadm trigger --subsystem-match=input --action=change
udevadm trigger --subsystem-match=misc --sysname-match=uinput --action=change
udevadm settle
# uaccess normally applies the ACL during the triggers. Also grant the invoking
# desktop user explicitly for this boot (handles uinput without a seat tag).
if [ -n "${SUDO_UID:-}" ] && [ "$SUDO_UID" -gt 0 ]; then
    setfacl -m "u:$SUDO_UID:rw" /dev/uinput
    python3 - "$SUDO_UID" <<'PY'
import evdev
import subprocess
import sys
for path in evdev.list_devices():
    device = evdev.InputDevice(path)
    try:
        caps = device.capabilities()
        mouse = (evdev.ecodes.REL_X in caps.get(evdev.ecodes.EV_REL, []) and
                 evdev.ecodes.REL_Y in caps.get(evdev.ecodes.EV_REL, []) and
                 evdev.ecodes.BTN_LEFT in caps.get(evdev.ecodes.EV_KEY, []))
        properties = subprocess.check_output(
            ['udevadm', 'info', '--query=property', '--name=' + path], text=True).splitlines()
        observer = ('ID_INPUT_KEYBOARD=1' in properties or 'ID_INPUT_TOUCHPAD=1' in properties)
        if not device.name.startswith('CrossGestures virtual ') and (mouse or observer):
            permissions = ':rw' if mouse else ':r'
            subprocess.run(['setfacl', '-m', 'u:' + sys.argv[1] + permissions, path], check=True)
    finally:
        device.close()
PY
fi
printf '%s\n' 'Device access installed. Run wgestures --enable as your desktop user.'
