#!/usr/bin/env python3
"""Run a panel smoke script in a disposable headless GNOME session.

Usage: python3 tools/test-gnome-panel-native.py tools/gnome-panel-*-smoke.js /absolute/report
For the real screenshot test, set CROSSGESTURES_SNIPASTE_APP to Snipaste's AppRun.
That test additionally isolates IPC and /dev/shm so CLI requests cannot reach the
user's resident Snipaste. No installed extension or desktop profile is modified.
"""
import json, os, shutil, subprocess, sys, tempfile
from pathlib import Path
root = Path(__file__).resolve().parents[1]
script = Path(sys.argv[1]).resolve()
output = Path(sys.argv[2]).resolve(); output.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory(prefix='crossgestures-screenshot-') as temp:
    work = Path(temp)
    for name in ('home', 'config', 'cache', 'data', 'runtime', 'tmp'):
        (work/name).mkdir(mode=0o700)
    extension = work/'data/gnome-shell/extensions/wgestures@yingdev.com'
    shutil.copytree(root/'gnome-extension', extension, ignore=shutil.ignore_patterns('tests'))
    subprocess.run(['glib-compile-schemas', '--strict', str(extension/'schemas')], check=True)
    env = dict(os.environ, HOME=str(work/'home'), XDG_CONFIG_HOME=str(work/'config'),
               XDG_CACHE_HOME=str(work/'cache'), XDG_DATA_HOME=str(work/'data'),
               XDG_RUNTIME_DIR=str(work/'runtime'), TMPDIR=str(work/'tmp'), GSETTINGS_BACKEND='keyfile',
               GSETTINGS_SCHEMA_DIR=str(extension/'schemas'),
               CROSSGESTURES_SCREENSHOT_REPORT_DIR=str(output),
               CROSSGESTURES_TRANSFER_REPORT_DIR=str(output),
               CROSSGESTURES_PAGES_REPORT_DIR=str(output),
               CROSSGESTURES_SCALE_REPORT_DIR=str(output),
               MUTTER_WM_CLASS_FILTER='Gnome-shell-perf-helper,CrossGesturesFixture,wayland-input-fixture.py,main.py,Snipaste',
               SHELL_BACKGROUND_IMAGE='/usr/share/gnome-shell/perf-background.xml',
               XDG_CURRENT_DESKTOP='GNOME', XDG_SESSION_TYPE='wayland')
    for key in ('DBUS_SESSION_BUS_ADDRESS','DISPLAY','WAYLAND_DISPLAY','XDG_SESSION_ID','SESSION_MANAGER'):
        env.pop(key, None)
    code = '''
import subprocess, sys
subprocess.run(['gsettings','set','org.gnome.shell','enabled-extensions',"['wgestures@yingdev.com']"],check=True)
subprocess.run(['gsettings','set','org.gnome.desktop.interface','enable-animations','false'],check=True)
subprocess.run(['gsettings','set','org.gnome.desktop.interface','enable-hot-corners','false'],check=True)
sys.exit(subprocess.call(['/usr/bin/gnome-shell','--headless','--wayland','--virtual-monitor','1280x720',
 '--wayland-display','gnome-shell-test-display','--automation-script',sys.argv[1]]))
'''
    with (output/'native.log').open('w') as log:
        command=['dbus-run-session','--','/usr/bin/python3','-c',code,str(script)]
        if env.get('CROSSGESTURES_SNIPASTE_APP'):
            env['CROSSGESTURES_PRIVATE_IPC']='1'
            command=['unshare','--user','--map-root-user','--ipc','--mount','--fork','--kill-child=KILL',
                     '/usr/bin/python3','-c',
                     "import ctypes,os,sys; assert ctypes.CDLL(None).mount(b'tmpfs',b'/dev/shm',b'tmpfs',0,None)==0; os.execvp(sys.argv[1],sys.argv[1:])"]+command
        result = subprocess.run(command,
                                env=env,stdout=log,stderr=subprocess.STDOUT,timeout=100)
    print(json.dumps({'exitCode':result.returncode,'log':str(output/'native.log')}))
    sys.exit(result.returncode)
