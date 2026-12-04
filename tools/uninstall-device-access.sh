#!/bin/sh
# Revoke access installed by install-device-access.sh. Stop wgestures first.
set -eu
if [ "$(id -u)" -ne 0 ]; then echo 'Run with sudo.' >&2; exit 1; fi
rm -f /etc/udev/rules.d/70-crossgestures-input.rules /etc/modules-load.d/crossgestures-uinput.conf
udevadm control --reload-rules
if [ -n "${SUDO_UID:-}" ] && [ "$SUDO_UID" -gt 0 ]; then
    python3 - "$SUDO_UID" <<'PYCODE'
import evdev, subprocess, sys
paths = ['/dev/uinput']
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
        # Match the explicit ACL recipients in install-device-access.sh. A
        # udev retrigger alone does not reliably revoke manually added ACLs.
        if not device.name.startswith('CrossGestures virtual ') and (mouse or observer):
            paths.append(path)
    finally:
        device.close()
for path in paths:
    subprocess.run(['setfacl', '-x', 'u:' + sys.argv[1], path], check=False)
PYCODE
fi
udevadm trigger --subsystem-match=input --action=change
udevadm trigger --subsystem-match=misc --sysname-match=uinput --action=change
printf '%s\n' 'CrossGestures device access removed. Existing open descriptors close when the daemon exits.'
