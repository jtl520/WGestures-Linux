"""Unprivileged evdev/uinput mouse backend for Linux desktop sessions.

Device access is granted once by the administrator using udev/uaccess. No
configuration, shell command, or desktop action is executed as root.
"""
from __future__ import print_function, unicode_literals

import glob
import json
import logging
import os
import selectors
import signal
import subprocess
import time

from .config import resolve_gesture
from .evdev_input import MouseFilter
from .settings import Settings
from .shortcut import _parts as parse_accelerator, copy_accelerator, paste_accelerator
from .storage import ConfigStore, runtime_directory

PREFIX = 'CrossGestures virtual '
LOG = logging.getLogger('wgestures.evdev')


def status_path():
    return os.path.join(runtime_directory(), 'evdev-status.json')


def eligible(device, ecodes):
    caps = device.capabilities()
    return (not device.name.startswith(PREFIX) and
            ecodes.REL_X in caps.get(ecodes.EV_REL, []) and
            ecodes.REL_Y in caps.get(ecodes.EV_REL, []) and
            ecodes.BTN_LEFT in caps.get(ecodes.EV_KEY, []))


def probe_evdev():
    result = {'module': False, 'uinput': False, 'devices': [], 'errors': [], 'daemon': None}
    try:
        import evdev
        result['module'] = True
    except ImportError:
        result['errors'].append('缺少 python3-evdev')
        return result
    try:
        fd = os.open('/dev/uinput', os.O_WRONLY | os.O_NONBLOCK)
        os.close(fd)
        result['uinput'] = True
    except OSError as error:
        result['errors'].append('无法访问 /dev/uinput：' + str(error))
    for path in sorted(glob.glob('/dev/input/event*')):
        try:
            device = evdev.InputDevice(path)
            try:
                if eligible(device, evdev.ecodes):
                    result['devices'].append({'path': path, 'name': device.name})
            finally:
                device.close()
        except OSError:
            pass
    if not result['devices']:
        result['errors'].append('未发现可读取的相对坐标鼠标；需要设备授权（触摸板/绝对坐标设备不接管）')
    try:
        with open(status_path()) as stream:
            status = json.load(stream)
        # Prevent a stale file or a reused PID from masquerading as a live backend.
        with open('/proc/{0}/stat'.format(int(status['pid']))) as stream:
            start = stream.read().rsplit(')', 1)[1].split()[19]
        if start == status.get('processStart'):
            result['daemon'] = status
    except (OSError, ValueError, KeyError, TypeError):
        pass
    result['available'] = result['module'] and result['uinput'] and bool(result['devices'])
    return result


class ShellBridge(object):
    def __init__(self):
        self.available = False
        self.last_motion = 0
        self.refresh()

    def refresh(self):
        from .diagnostics import probe_gnome
        runtime = probe_gnome().get('runtime') or {}
        self.available = bool(runtime.get('integrationReady'))

    def call(self, method, payload=None, require_reply=False):
        if not self.available:
            if require_reply:
                raise RuntimeError('桌面动作接口已断开，未执行动作')
            return {}
        from .diagnostics import _dbus_call, CAPABILITY_PATH, CAPABILITY_INTERFACE
        try:
            result = _dbus_call('org.gnome.Shell', CAPABILITY_PATH, CAPABILITY_INTERFACE,
                                method, '(s)' if payload is not None else None,
                                (json.dumps(payload),) if payload is not None else (), timeout=250)
            return json.loads(result[0]) if result and result[0] else {}
        except Exception as error:
            LOG.warning('Shell integration unavailable: %s', error)
            self.available = False
            if require_reply:
                # A D-Bus timeout only stops waiting for the reply. The remote
                # action may already have run, or may still be queued to run.
                raise RuntimeError('桌面动作结果未确认；为避免重复执行，未重试：' + str(error)) from error
            return {}

    def begin(self):
        return self.call('BeginGesture')

    def motion(self):
        now = time.monotonic()
        if now - self.last_motion >= 1.0 / 60:
            self.call('MoveGesture')
            self.last_motion = now


class DeviceActions(object):
    def __init__(self, keyboard, settings, bridge):
        self.keyboard, self.settings, self.bridge = keyboard, settings, bridge

    def shortcut(self, accelerator):
        from evdev import ecodes as e
        modifiers, key = parse_accelerator(accelerator)
        aliases = {'Control': 'LEFTCTRL', 'Shift': 'LEFTSHIFT', 'Alt': 'LEFTALT',
                   'Super': 'LEFTMETA', 'Return': 'ENTER', 'Escape': 'ESC',
                   'Page_Up': 'PAGEUP', 'Page_Down': 'PAGEDOWN', 'BackSpace': 'BACKSPACE',
                   'AudioMute': 'MUTE', 'AudioLowerVolume': 'VOLUMEDOWN', 'AudioRaiseVolume': 'VOLUMEUP'}
        keys = []
        for name in modifiers + [key]:
            code = getattr(e, 'KEY_' + aliases.get(name, name.upper()), None)
            if code is None:
                raise ValueError('设备后端不支持该按键：' + name)
            keys.append(code)
        pressed = []
        try:
            for code in keys:
                self.keyboard.write(e.EV_KEY, code, 1)
                self.keyboard.syn()
                pressed.append(code)
                time.sleep(0.005)
        finally:
            for code in reversed(pressed):
                self.keyboard.write(e.EV_KEY, code, 0)
                self.keyboard.syn()

    def execute(self, action, context):
        # GNOME uses its current keymap and native window APIs. On other desktops
        # the portable fallback offers physical-key shortcuts and launch/commands.
        if (not self.bridge.available and context.get('windowId') is not None and
                action['type'] in ('ShortcutAction', 'CopyAction', 'PasteAction', 'WindowAction')):
            raise RuntimeError('桌面连接已断开，无法确认原目标窗口；已取消动作')
        if self.bridge.available and action['type'] not in ('PauseAction', 'NoopAction'):
            response = self.bridge.call('ExecuteAction', {'action': action, 'context': context}, require_reply=True)
            if response.get('ok'):
                return True
            raise RuntimeError(response.get('error') or '桌面动作返回了未知结果；为避免重复执行，未重试')
        kind = action['type']
        if kind == 'ShortcutAction': self.shortcut(action['accelerator'])
        elif kind == 'CopyAction': self.shortcut(copy_accelerator(context.get('identity')))
        elif kind == 'PasteAction': self.shortcut(paste_accelerator(context.get('identity')))
        elif kind == 'PauseAction': self.settings.set('paused', True)
        elif kind == 'NoopAction': return False
        elif kind == 'CommandAction':
            subprocess.Popen(['/bin/sh', '-lc', action['command']], start_new_session=True)
        elif kind == 'LaunchAction':
            from gi.repository import Gio
            target = action['target']
            if os.path.isabs(target): target = Gio.File.new_for_path(target).get_uri()
            Gio.AppInfo.launch_default_for_uri(target, None)
        elif kind == 'WindowAction':
            raise RuntimeError('当前桌面没有窗口控制接口；基础手势仍可使用')
        else: raise ValueError('不支持的动作：' + kind)
        return False


class EvdevBackend(object):
    def __init__(self):
        import evdev
        from gi.repository import Gio
        self.evdev = evdev
        class OutputDevice(evdev.UInput):
            # Output devices need /dev/uinput only. python-evdev otherwise waits
            # for permission to read back the keyboard event node, which we
            # deliberately never grant. No backend code uses that readback fd.
            def _find_device(self, *_args):
                return None
        self.output_device = OutputDevice
        self.settings = Settings()
        self.store = ConfigStore()
        self.bridge = ShellBridge()
        self.selector = selectors.DefaultSelector()
        self.devices = {}
        self.keyboard = None
        self.actions = None
        self.stopping = False
        self.last_error = None
        self.system_bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        # Resolve the session for this process, not an arbitrary user's session.
        session = os.environ.get('XDG_SESSION_ID')
        from gi.repository import GLib
        method = 'GetSession' if session else 'GetSessionByPID'
        params = GLib.Variant('(s)', (session,)) if session else GLib.Variant('(u)', (os.getpid(),))
        try:
            self.session_path = self.system_bus.call_sync('org.freedesktop.login1', '/org/freedesktop/login1',
                'org.freedesktop.login1.Manager', method, params, None, Gio.DBusCallFlags.NONE, 1000, None).unpack()[0]
        except GLib.Error:
            # Desktop launchers / systemd user services may live outside a login
            # scope. Resolve only this UID's single active local graphical seat.
            sessions = self.system_bus.call_sync('org.freedesktop.login1', '/org/freedesktop/login1',
                'org.freedesktop.login1.Manager', 'ListSessions', None, None,
                Gio.DBusCallFlags.NONE, 1000, None).unpack()[0]
            candidates = []
            for _, uid, _, seat, path in sessions:
                if uid != os.getuid() or not seat:
                    continue
                props = self.system_bus.call_sync('org.freedesktop.login1', path,
                    'org.freedesktop.DBus.Properties', 'GetAll',
                    GLib.Variant('(s)', ('org.freedesktop.login1.Session',)), None,
                    Gio.DBusCallFlags.NONE, 1000, None).unpack()[0]
                if props.get('Active') and not props.get('Remote') and props.get('Type') in ('wayland', 'x11'):
                    candidates.append(path)
            if len(candidates) != 1:
                raise RuntimeError('无法唯一确定本用户的活动图形会话；请从桌面终端启动')
            self.session_path = candidates[0]

    def session_active(self):
        from gi.repository import Gio, GLib
        try:
            props = self.system_bus.call_sync('org.freedesktop.login1', self.session_path,
                'org.freedesktop.DBus.Properties', 'GetAll',
                GLib.Variant('(s)', ('org.freedesktop.login1.Session',)), None,
                Gio.DBusCallFlags.NONE, 500, None).unpack()[0]
            return props.get('Active') is True and not props.get('LockedHint', True)
        except Exception:
            return False

    def gesture(self, button, result, context):
        shell_finished = False
        try:
            if not result: return
            config = self.store.load()['config']
            matched = resolve_gesture(config, context.get('identity', {}), button, result['directions'], result)
            if matched:
                shell_finished = self.actions.execute(matched['action'], context) is True
        except Exception as error:
            self.last_error = str(error)
            LOG.error('Gesture action failed: %s', error)
        finally:
            # Successful Shell actions finish the overlay themselves. Clearing
            # it first would discard the path needed for labels and fading.
            if not shell_finished:
                self.bridge.call('EndGesture')

    def attach(self, path):
        e = self.evdev.ecodes
        device = self.evdev.InputDevice(path)
        virtual = None
        try:
            if not eligible(device, e) or device.active_keys():
                device.close()
                return
            caps = {kind: values for kind, values in device.capabilities().items()
                    if kind not in (e.EV_SYN, e.EV_FF)}
            virtual = self.output_device(caps, name=PREFIX + 'mouse ' + os.path.basename(path),
                vendor=device.info.vendor, product=device.info.product, version=device.info.version,
                bustype=device.info.bustype)
            # Wait for the compositor to enumerate the new pointer before grabbing
            # the physical one; no events are withheld during this interval.
            time.sleep(0.1)
            device.grab()
            filt = MouseFilter(virtual.write, self.gesture, self.bridge.begin, self.bridge.motion,
                               (lambda: self.bridge.call('TogglePanel')) if self.bridge.available else None)
            filt.configure(self.settings)
            self.selector.register(device.fd, selectors.EVENT_READ, path)
            self.devices[path] = (device, virtual, filt)
        except Exception:
            if virtual: virtual.close()
            device.close()
            raise

    def detach(self, path):
        device, virtual, filt = self.devices.pop(path)
        self.selector.unregister(device.fd)
        try: filt.release()
        except OSError: pass
        try: device.ungrab()
        except OSError: pass
        device.close()
        virtual.close()
        self.bridge.call('EndGesture')

    def refresh(self):
        active = self.session_active() and self.settings.get('enabled') and not self.settings.get('paused')
        paths = set(self.evdev.list_devices()) if active else set()
        selected = os.environ.get('WGESTURES_INPUT_DEVICES')
        if selected:
            paths.intersection_update(selected.split(os.pathsep))
        for path in list(self.devices):
            if path not in paths: self.detach(path)
        if active:
            if self.keyboard is None:
                e = self.evdev.ecodes
                keys = [value for name, value in vars(e).items() if name.startswith('KEY_') and isinstance(value, int) and value < e.BTN_MISC]
                self.keyboard = self.output_device({e.EV_KEY: sorted(set(keys))}, name=PREFIX + 'keyboard')
                self.actions = DeviceActions(self.keyboard, self.settings, self.bridge)
            self.bridge.refresh()
            for path in sorted(paths - set(self.devices)):
                try: self.attach(path)
                except (OSError, RuntimeError) as error:
                    self.last_error = str(error)
                    LOG.warning('Cannot attach %s: %s', path, error)
            for _, _, filt in self.devices.values():
                filt.on_panel = (lambda: self.bridge.call('TogglePanel')) if self.bridge.available else None
                filt.configure(self.settings)
        elif self.keyboard:
            self.keyboard.close()
            self.keyboard = self.actions = None
        with open('/proc/self/stat') as stream:
            start = stream.read().rsplit(')', 1)[1].split()[19]
        state = {'pid': os.getpid(), 'processStart': start, 'active': active,
                 'devices': list(self.devices), 'inputReady': active and bool(self.devices),
                 'shellIntegration': self.bridge.available, 'lastError': self.last_error}
        os.makedirs(runtime_directory(), mode=0o700, exist_ok=True)
        temporary = status_path() + '.tmp'
        with open(temporary, 'w') as stream: json.dump(state, stream)
        os.replace(temporary, status_path())

    def run(self):
        from gi.repository import GLib
        logging.basicConfig(level=logging.INFO)
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda *_: setattr(self, 'stopping', True))
        next_refresh = 0
        try:
            while not self.stopping:
                context = GLib.MainContext.default()
                while context.pending(): context.iteration(False)
                if time.monotonic() >= next_refresh:
                    self.refresh()
                    next_refresh = time.monotonic() + 0.5
                for key, _ in self.selector.select(0.03):
                    path = key.data
                    device, _, filt = self.devices[path]
                    try:
                        for event in device.read(): filt.process(event.type, event.code, event.value)
                    except BlockingIOError: pass
                    except (OSError, RuntimeError) as error:
                        self.last_error = str(error)
                        self.detach(path)
        finally:
            for path in list(self.devices): self.detach(path)
            if self.keyboard: self.keyboard.close()
            self.selector.close()
            try: os.unlink(status_path())
            except OSError: pass
        return 0
