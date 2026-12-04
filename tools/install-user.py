#!/usr/bin/env python3
"""Install a reversible, self-contained user build without root permissions."""
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import time

root = Path(__file__).resolve().parent.parent
home = Path.home()
data = Path(os.environ.get('XDG_DATA_HOME', home / '.local/share'))
config = Path(os.environ.get('XDG_CONFIG_HOME', home / '.config'))
runtime = home / '.local/lib/crossgestures'
binary = home / '.local/bin/wgestures'
extension = data / 'gnome-shell/extensions/wgestures@yingdev.com'
backup = data / 'crossgestures-backups' / time.strftime('%Y%m%d-%H%M%S')
manifest = []


def preserve(path):
    manifest.append(str(path))
    if not path.exists():
        return
    destination = backup / str(path).lstrip('/')
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(path), str(destination))


for target in (runtime, binary, extension, data / 'applications/wgestures.desktop',
               config / 'autostart/wgestures-autostart.desktop'):
    preserve(target)
backup.mkdir(parents=True, exist_ok=True)
(backup / 'manifest.json').write_text(json.dumps(manifest, indent=2))
shutil.copytree(root / 'linux', runtime, ignore=shutil.ignore_patterns('__pycache__', 'tests'))
(runtime / 'defaults').mkdir(parents=True, exist_ok=True)
shutil.copy2(root / 'gnome-extension/defaults/panel-skins.json',
             runtime / 'defaults/panel-skins.json')
shutil.copytree(root / 'settings-ui', runtime / 'settings-ui')
# Keep the permission repair command usable after moving/removing this checkout.
for resource in ('tools/install-device-access.sh',
                 'packaging/linux/70-crossgestures-input.rules'):
    destination = runtime / resource
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(root / resource, destination)
shutil.copytree(root / 'gnome-extension', extension, ignore=shutil.ignore_patterns('tests'))
subprocess.run(['glib-compile-schemas', str(extension / 'schemas')], check=True)
binary.parent.mkdir(parents=True, exist_ok=True)
binary.write_text('#!/bin/sh\nexport GSETTINGS_SCHEMA_DIR=' + shlex.quote(str(extension / 'schemas')) +
                  '\nexec /usr/bin/python3 ' + shlex.quote(str(runtime / 'main.py')) + ' "$@"\n')
binary.chmod(0o755)
# Desktop Exec has different escaping rules from shell quoting.
exec_path = '"' + str(binary).replace('\\', '\\\\').replace('"', '\\"').replace('`', '\\`').replace('$', '\\$') + '"'
for name, destination in [('wgestures.desktop', data / 'applications/wgestures.desktop'),
                          ('wgestures-autostart.desktop', config / 'autostart/wgestures-autostart.desktop')]:
    text = (root / 'packaging' / name).read_text().replace('Exec=wgestures', 'Exec=' + exec_path).replace('TryExec=wgestures', 'TryExec=' + str(binary))
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(text)
# Also admits future Shell versions without changing other extensions' settings.
import sys
sys.path.insert(0, str(runtime))
from wgestures.gnome import prepare_extension
if os.environ.get("XDG_CURRENT_DESKTOP", "").lower().find("gnome") >= 0:
    prepare_extension()
print('Installed user build: ' + str(binary))
print('Rollback backup: ' + str(backup))
print('Enable: ' + str(binary) + ' --enable')
from wgestures.device_access import installation_keyboard_notice
notice = installation_keyboard_notice()
if notice:
    print('安装检查：' + notice)
