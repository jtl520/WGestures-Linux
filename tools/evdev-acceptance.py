#!/usr/bin/env python3
"""Exercise real kernel input capture using one virtual source and a focused fixture.

Never grabs a physical mouse. Requires the same uinput access as the application.
Run from the repository root in an active local graphical session.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

os.environ['GDK_BACKEND'] = 'x11'
import evdev
from evdev import ecodes as e
import gi
gi.require_version('Gtk', '3.0')
gi.require_version('GdkX11', '3.0')
from gi.repository import Gtk, Gdk, GdkX11
from Xlib import X, display, protocol

root = Path(__file__).resolve().parent.parent
output = root / 'build/verification'
output.mkdir(parents=True, exist_ok=True)
connection = display.Display()
xroot = connection.screen().root
pointer_before = xroot.query_pointer()
active_atom = connection.intern_atom('_NET_ACTIVE_WINDOW')
active_before = xroot.get_full_property(active_atom, X.AnyPropertyType)
window = Gtk.Window(title='CrossGestures input verification')
window.set_default_size(640, 460)
area = Gtk.DrawingArea()
area.set_can_focus(True)
area.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK |
                Gdk.EventMask.KEY_PRESS_MASK | Gdk.EventMask.KEY_RELEASE_MASK)
window.add(area)
events = []

def record(_widget, event):
    if event.type in (Gdk.EventType.BUTTON_PRESS, Gdk.EventType.BUTTON_RELEASE):
        events.append({'type': 'button', 'press': event.type == Gdk.EventType.BUTTON_PRESS, 'button': event.button})
    else:
        events.append({'type': 'key', 'press': event.type == Gdk.EventType.KEY_PRESS, 'key': Gdk.keyval_name(event.keyval)})
    return True

for event_name in ('button-press-event', 'button-release-event', 'key-press-event', 'key-release-event'):
    area.connect(event_name, record)
window.show_all()
area.grab_focus()

def settle(seconds=0.15):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        while Gtk.events_pending(): Gtk.main_iteration()
        time.sleep(0.005)


def activate(xid):
    target = connection.create_resource_object('window', xid)
    event = protocol.event.ClientMessage(window=target, client_type=active_atom, data=(32, [2, X.CurrentTime, 0, 0, 0]))
    xroot.send_event(event, event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask)
    connection.sync()


def require_focus():
    current = xroot.get_full_property(active_atom, X.AnyPropertyType)
    if current is None or current.value[0] != xid:
        raise RuntimeError('Fixture lost focus; stopped before injecting test input')


source = child = None
result = {'passed': False}
try:
    settle()
    xid = window.get_window().get_xid()
    window.present_with_time(GdkX11.x11_get_server_time(window.get_window()))
    activate(xid)
    settle(0.4)
    connection.create_resource_object('window', xid).set_input_focus(X.RevertToParent, X.CurrentTime)
    connection.sync()
    settle(0.2)
    require_focus()
    translated = xroot.translate_coords(connection.create_resource_object('window', xid), 300, 300)
    xroot.warp_pointer(translated.x, translated.y)
    connection.sync()
    settle()
    source = evdev.UInput({e.EV_KEY: [e.BTN_LEFT, e.BTN_RIGHT, e.BTN_MIDDLE, e.BTN_SIDE, e.BTN_EXTRA],
                          e.EV_REL: [e.REL_X, e.REL_Y, e.REL_WHEEL]}, name='CrossGestures acceptance source')
    if source.device is None: raise RuntimeError('Test pointer was not granted device access')
    with tempfile.TemporaryDirectory(prefix='crossgestures-acceptance-') as temporary:
        directory = Path(temporary)
        (directory / 'config/wgestures').mkdir(parents=True)
        (directory / 'runtime').mkdir(mode=0o700)
        config = json.loads((root / 'gnome-extension/defaults/gestures-v1.json').read_text())
        for action in config['actions']:
            if action['id'] == 'smart-copy': action.update(type='ShortcutAction', accelerator='Ctrl+C')
        (directory / 'config/wgestures/gestures-v1.json').write_text(json.dumps(config))
        env = dict(os.environ, XDG_CONFIG_HOME=str(directory / 'config'), XDG_RUNTIME_DIR=str(directory / 'runtime'),
                   GSETTINGS_BACKEND='keyfile', GSETTINGS_SCHEMA_DIR=str(root / 'build/wgestures@yingdev.com/schemas'),
                   WGESTURES_INPUT_DEVICES=source.device.path)
        log = open(output / 'evdev-runtime.log', 'w')
        child = subprocess.Popen([sys.executable, str(root / 'linux/main.py'), '--daemon'], env=env,
                                 stdout=log, stderr=log)
        statusfile = directory / 'runtime/wgestures/evdev-status.json'
        for _ in range(100):
            settle(0.1)
            if child.poll() is not None: raise RuntimeError('Backend exited: ' + (output / 'evdev-runtime.log').read_text())
            if statusfile.exists() and json.loads(statusfile.read_text()).get('inputReady'): break
        else: raise RuntimeError('Input backend did not become ready')
        status = json.loads(statusfile.read_text())
        if status['devices'] != [source.device.path]: raise RuntimeError('Test must capture only its virtual source')
        activate(xid)
        settle(0.2)
        translated = xroot.translate_coords(connection.create_resource_object('window', xid), 300, 300)
        xroot.warp_pointer(translated.x, translated.y)
        connection.sync()
        settle(0.3)
        print('Test position:', translated.x, translated.y, 'actual:', xroot.query_pointer().root_x, xroot.query_pointer().root_y, flush=True)
        events.clear()
        require_focus()
        def send(kind, code, value):
            source.write(kind, code, value); source.syn(); settle(0.06)
        send(e.EV_KEY, e.BTN_RIGHT, 1)
        send(e.EV_KEY, e.BTN_RIGHT, 0)
        settle()
        if [v for v in events if v['type'] == 'button'] != [
                {'type': 'button', 'press': True, 'button': 3}, {'type': 'button', 'press': False, 'button': 3}]:
            raise RuntimeError('Short click replay mismatch: ' + str(events))
        require_focus()
        send(e.EV_KEY, e.BTN_RIGHT, 1)
        for _ in range(6): send(e.EV_REL, e.REL_Y, -12)
        send(e.EV_KEY, e.BTN_RIGHT, 0)
        settle(0.4)
        keys = [v for v in events if v['type'] == 'key']
        if not any(v['key'].lower() == 'c' and v['press'] for v in keys):
            raise RuntimeError('Gesture did not deliver Ctrl+C: ' + str(events))
        if not any(v['key'] == 'Control_L' and v['press'] for v in keys): raise RuntimeError('Control modifier missing')
        if len([v for v in events if v['type'] == 'button']) != 2: raise RuntimeError('Gesture leaked click')
        if sum(1 if v['press'] else -1 for v in keys) != 0: raise RuntimeError('Unbalanced virtual keys')
        # A physical report can contain both the final movement and the release,
        # in either order. Both must produce exactly one gesture and no click.
        for release_first in (False, True):
            require_focus()
            xroot.warp_pointer(translated.x, translated.y)
            connection.sync()
            settle()
            before = len(events)
            send(e.EV_KEY, e.BTN_RIGHT, 1)
            frame = [(e.EV_REL, e.REL_Y, -72), (e.EV_KEY, e.BTN_RIGHT, 0)]
            if release_first: frame.reverse()
            for event in frame: source.write(*event)
            source.syn()
            settle(0.4)
            received = events[before:]
            if any(v['type'] == 'button' for v in received):
                raise RuntimeError('Final motion frame leaked a click: ' + str(received))
            pressed = [v['key'] for v in received if v['type'] == 'key' and v['press']]
            released = [v['key'] for v in received if v['type'] == 'key' and not v['press']]
            if pressed != ['Control_L', 'c'] or released != ['c', 'Control_L']:
                raise RuntimeError('Final motion frame was not executed once: ' + str(received))
        # Pause releases the device and resume captures it again without a restart.
        for value in ('true', 'false'):
            subprocess.run(['gsettings', 'set', 'org.gnome.shell.extensions.wgestures', 'paused', value], env=env, check=True)
            for _ in range(50):
                settle(0.1)
                paused_status = json.loads(statusfile.read_text())
                if paused_status['inputReady'] != (value == 'true'): break
            else: raise RuntimeError('Pause/resume state mismatch: ' + str(paused_status))
        result = {'passed': True, 'shortClick': True, 'gestureShortcut': True, 'noClickLeak': True,
                  'balancedKeys': True, 'pauseResume': True, 'finalMotionFrameBothOrders': True,
                  'capturedOnlyTestDevice': True, 'events': events}
        child.terminate(); child.wait(timeout=5); child = None
        log.close()
finally:
    if child is not None:
        child.terminate()
        try: child.wait(timeout=5)
        except subprocess.TimeoutExpired: child.kill(); child.wait()
    if source is not None: source.close()
    current = xroot.get_full_property(active_atom, X.AnyPropertyType)
    if current is not None and current.value[0] == window.get_window().get_xid():
        if active_before is not None and active_before.value[0]: activate(active_before.value[0])
        xroot.warp_pointer(pointer_before.root_x, pointer_before.root_y)
        connection.sync()
    window.destroy()
    connection.close()
    (output / 'evdev-result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2))
print(json.dumps(result, ensure_ascii=False, indent=2))
