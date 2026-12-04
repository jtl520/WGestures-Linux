"""Unprivileged evdev/uinput mouse backend for Linux desktop sessions.

Device access is granted once by the administrator using udev/uaccess. No
configuration, shell command, or desktop action is executed as root.
"""
from __future__ import print_function, unicode_literals

import glob
import errno
import json
import logging
import os
import selectors
import signal
import subprocess
import time

from .config import resolve_gesture
from .ctrl_tap import CtrlTapTracker
from .device_access import device_access_command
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


def eligible_observer(device, ecodes):
    """Keyboards and absolute pointers are observed, never exclusively grabbed."""
    keys = device.capabilities().get(ecodes.EV_KEY, [])
    return (not device.name.startswith(PREFIX) and
            (any(0 < code < ecodes.BTN_MISC for code in keys) or ecodes.BTN_LEFT in keys))


def has_control_key(device, ecodes):
    keys = device.capabilities().get(ecodes.EV_KEY, [])
    return ecodes.KEY_LEFTCTRL in keys or ecodes.KEY_RIGHTCTRL in keys


def _is_keyboard_path(path):
    # udev properties remain readable even when opening the event node is
    # denied. Do not mistake an inaccessible mouse/power button for a keyboard.
    try:
        properties = subprocess.check_output(
            ['udevadm', 'info', '--query=property', '--name=' + path],
            stderr=subprocess.DEVNULL, universal_newlines=True, timeout=2)
        return 'ID_INPUT_KEYBOARD=1' in properties.splitlines()
    except (OSError, subprocess.SubprocessError):
        return False


def _ctrl_access_error(permission_denied=False):
    reason = ('缺少键盘读取权限' if permission_denied else
              '未发现可读取的 Ctrl 键盘（未授权或未连接）')
    return ('Ctrl 入口不可用：' + reason + '。请确认键盘已连接，并在系统终端执行：' +
            device_access_command() + '；完成后会自动重新检测，可用 wgestures --diagnose 检查。')


def ctrl_panel_notice(probe, enabled=True):
    """Explain a partial failure without disabling the mouse input backend."""
    if not enabled:
        return None
    # A fresh access probe takes priority over a running older daemon's vague
    # error (or stale success), especially immediately after a user upgrade.
    if not probe.get('ctrlPanelAvailable'):
        return probe.get('ctrlPanelError') or _ctrl_access_error()
    daemon = probe.get('daemon') or {}
    if not daemon:
        return 'Ctrl 入口未就绪：输入进程未运行，请执行 wgestures --enable。'
    if not daemon.get('ctrlPanelReady'):
        return 'Ctrl 入口未就绪：' + (daemon.get('ctrlPanelError') or
            '输入进程尚未接入键盘，请稍后重试；升级后仍不可用时请重新启动 CrossGestures。')
    return None


def probe_evdev():
    result = {'module': False, 'uinput': False, 'devices': [], 'keyboards': [],
              'unreadableKeyboards': [],
              'ctrlPanelAvailable': False, 'ctrlPanelError': None, 'errors': [], 'daemon': None}
    try:
        import evdev
        result['module'] = True
    except ImportError:
        result['errors'].append('缺少 python3-evdev')
        result['ctrlPanelError'] = ('Ctrl 入口不可用：缺少 python3-evdev。请在系统终端执行：' +
                                    device_access_command())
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
                if eligible_observer(device, evdev.ecodes) and has_control_key(device, evdev.ecodes):
                    result['keyboards'].append({'path': path, 'name': device.name})
            finally:
                device.close()
        except OSError as error:
            if error.errno in (errno.EACCES, errno.EPERM) and _is_keyboard_path(path):
                result['unreadableKeyboards'].append(path)
    if not result['devices']:
        result['errors'].append('未发现可读取的相对坐标鼠标；需要设备授权（触摸板/绝对坐标设备不接管）')
    result['ctrlPanelAvailable'] = bool(result['keyboards'])
    if not result['ctrlPanelAvailable']:
        result['ctrlPanelError'] = _ctrl_access_error(bool(result['unreadableKeyboards']))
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
    def __init__(self, keyboard, settings, bridge, before_input=None):
        self.keyboard, self.settings, self.bridge = keyboard, settings, bridge
        self.before_input = before_input or (lambda: None)

    def shortcut(self, accelerator):
        self.before_input()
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
        self.before_input()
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
            # for permission to read back the generated event node. Output must
            # never become an input observer or feed its own Ctrl recognizer.
            def _find_device(self, *_args):
                return None
        self.output_device = OutputDevice
        self.settings = Settings()
        self.store = ConfigStore()
        self.bridge = ShellBridge()
        self.selector = selectors.DefaultSelector()
        self.devices = {}
        self.observers = {}
        self.ctrl_tap = CtrlTapTracker((evdev.ecodes.KEY_LEFTCTRL, evdev.ecodes.KEY_RIGHTCTRL))
        self._ctrl_enabled = False
        self._ctrl_epoch = time.time()
        self._ctrl_settings_signals = [self.settings.connect(key, self._cancel_ctrl)
            for key in ('enabled', 'paused', 'ctrl-panel-enabled')]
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
        self._watch_ctrl_session()

    def _watch_ctrl_session(self):
        from gi.repository import Gio
        # Polling alone misses a lock/unlock or seat switch completed inside a
        # refresh period. Observe boundaries for this process's session only.
        self._session_subscriptions = [self.system_bus.signal_subscribe(
            'org.freedesktop.login1', 'org.freedesktop.DBus.Properties', 'PropertiesChanged',
            self.session_path, 'org.freedesktop.login1.Session', Gio.DBusSignalFlags.NONE,
            self._ctrl_session_properties_changed)]
        for name in ('Lock', 'Unlock'):
            self._session_subscriptions.append(self.system_bus.signal_subscribe(
                'org.freedesktop.login1', 'org.freedesktop.login1.Session', name,
                self.session_path, None, Gio.DBusSignalFlags.NONE, self._cancel_ctrl))
        self._session_subscriptions.append(self.system_bus.signal_subscribe(
            'org.freedesktop.login1', 'org.freedesktop.login1.Manager', 'PrepareForSleep',
            '/org/freedesktop/login1', None, Gio.DBusSignalFlags.NONE, self._cancel_ctrl))

    def _ctrl_session_properties_changed(self, _connection, _sender, _path, _interface,
                                         _signal, parameters, *_args):
        try:
            interface, changed, invalidated = parameters.unpack()
            relevant = {'Active', 'LockedHint', 'State'}
            if interface == 'org.freedesktop.login1.Session' and relevant.intersection(
                    set(changed) | set(invalidated)):
                self._cancel_ctrl()
        except (AttributeError, TypeError, ValueError):
            self._cancel_ctrl()

    def _dispatch_pending(self):
        from gi.repository import GLib
        context = GLib.MainContext.default()
        while context.pending(): context.iteration(False)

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
            self.ctrl_tap.reset_device(path, device.active_keys())
            self.selector.register(device.fd, selectors.EVENT_READ, path)
            self.devices[path] = (device, virtual, filt)
        except Exception:
            self.ctrl_tap.remove_device(path)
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
        self.ctrl_tap.remove_device(path)
        self.bridge.call('EndGesture')

    def attach_observer(self, path):
        device = self.evdev.InputDevice(path)
        try:
            if not eligible_observer(device, self.evdev.ecodes):
                device.close()
                return
            # EVIOCGKEY is a snapshot, not a synthetic press. A Ctrl already
            # held when the observer starts must not fire when it is released.
            self.ctrl_tap.reset_device(path, device.active_keys())
            self.selector.register(device.fd, selectors.EVENT_READ, path)
            self.observers[path] = device
        except Exception:
            self.ctrl_tap.remove_device(path)
            device.close()
            raise

    def _cancel_ctrl(self, *_args):
        # The next refresh samples held keys again before recognizing taps.
        # This also covers an off/on setting change inside one refresh period.
        self._ctrl_enabled = False
        self._ctrl_epoch = time.time()
        self.ctrl_tap.cancel()

    def _resync_ctrl(self):
        # evdev's default event clock is CLOCK_REALTIME. A fresh epoch excludes
        # buffered presses from before re-enabling, even if they are already up
        # in EVIOCGKEY. Mouse events still pass through their ordinary filter.
        self._ctrl_epoch = time.time()
        self.ctrl_tap.reset()
        for path, device in ([(path, item[0]) for path, item in self.devices.items()] +
                             list(self.observers.items())):
            try: self.ctrl_tap.reset_device(path, device.active_keys())
            except OSError:
                if path in self.observers: self.detach_observer(path)
                else: self.detach(path)

    def _ctrl_allowed(self, timestamp):
        return (timestamp >= self._ctrl_epoch and self._ctrl_enabled and self.settings.get('enabled') and
                not self.settings.get('paused') and self.settings.get('ctrl-panel-enabled'))

    def detach_observer(self, path):
        device = self.observers.pop(path)
        self.selector.unregister(device.fd)
        device.close()
        self.ctrl_tap.remove_device(path)

    def _observe_ctrl(self, path, event):
        e = self.evdev.ecodes
        if event.type == e.EV_SYN and event.code == e.SYN_DROPPED:
            # Reopen and sample active keys instead of reconstructing lost
            # transitions. Never promote a release after a lost press to a tap.
            self.ctrl_tap.cancel()
            raise RuntimeError('Input observer queue overflow (SYN_DROPPED)')
        timestamp = event.timestamp()
        if not self._ctrl_allowed(timestamp):
            self.ctrl_tap.cancel()
            return
        if event.type == e.EV_KEY:
            if self.ctrl_tap.key(path, event.code, event.value, timestamp):
                # Session and Shell checks are repeated on release; a lock or
                # disabled setting must not slip through the refresh interval.
                active = self.session_active()
                # A sync GetAll may return the restored session state while
                # its preceding lock/unlock signals await GLib dispatch.
                self._dispatch_pending()
                if active and self._ctrl_allowed(timestamp) and self.bridge.available:
                    self.bridge.call('TogglePanelFromCtrl')
        elif event.type == e.EV_REL and event.code in (
                e.REL_WHEEL, e.REL_HWHEEL, getattr(e, 'REL_WHEEL_HI_RES', 11),
                getattr(e, 'REL_HWHEEL_HI_RES', 12)) and event.value:
            self.ctrl_tap.wheel()
        elif event.type == e.EV_ABS:
            # Touchpad scrolling is converted to wheel events by the compositor,
            # beyond evdev. A touch/motion cancels a pending Ctrl tap instead.
            self.ctrl_tap.cancel()

    def _read_input(self):
        # A desktop action can briefly delay this loop. Merge queued events
        # across devices by their kernel timestamps before deciding whether a
        # Ctrl release was isolated from a different keyboard or mouse.
        events = []
        for path, device in ([(path, item[0]) for path, item in self.devices.items()] +
                             list(self.observers.items())):
            try:
                events.extend((event.timestamp(), path, event) for event in device.read())
            except BlockingIOError:
                pass
            except OSError as error:
                self.last_error = str(error)
                if path in self.observers: self.detach_observer(path)
                else: self.detach(path)
        events.sort(key=lambda item: item[0])
        # Dispatch state changes queued while select/read was running before
        # consuming any candidate from that batch of input events.
        self._dispatch_pending()
        for _, path, event in events:
            if path not in self.devices and path not in self.observers:
                continue
            try:
                self._observe_ctrl(path, event)
                if path in self.devices:
                    self.devices[path][2].process(event.type, event.code, event.value)
            except (OSError, RuntimeError) as error:
                self.last_error = str(error)
                if path in self.observers: self.detach_observer(path)
                else: self.detach(path)

    def refresh(self):
        active = self.session_active() and self.settings.get('enabled') and not self.settings.get('paused')
        # python-evdev's list_devices requires read AND write permission. The
        # Ctrl observer also works with deliberately read-only keyboard ACLs.
        paths = {path for path in glob.glob('/dev/input/event*') if os.access(path, os.R_OK)} if active else set()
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
                self.actions = DeviceActions(self.keyboard, self.settings, self.bridge, self.ctrl_tap.cancel)
            self.bridge.refresh()
            ctrl_enabled = bool(self.settings.get('ctrl-panel-enabled') and self.bridge.available)
            if ctrl_enabled != self._ctrl_enabled:
                self._resync_ctrl()
            self._ctrl_enabled = ctrl_enabled
            for path in list(self.observers):
                device = self.observers[path]
                if path not in paths or not ctrl_enabled:
                    self.detach_observer(path)
                elif eligible(device, self.evdev.ecodes):
                    # A mouse held during startup is initially only observed.
                    # Once released, retry its ordinary gesture capture rather
                    # than leaving it permanently in keyboard-observer mode.
                    try:
                        if not device.active_keys(): self.detach_observer(path)
                    except OSError: self.detach_observer(path)
            for path in sorted(paths - set(self.devices)):
                if path in self.observers: continue
                try: self.attach(path)
                except (OSError, RuntimeError) as error:
                    self.last_error = str(error)
                    LOG.warning('Cannot attach %s: %s', path, error)
            if ctrl_enabled:
                for path in sorted(paths - set(self.devices) - set(self.observers)):
                    try: self.attach_observer(path)
                    except (OSError, RuntimeError) as error:
                        self.last_error = str(error)
                        LOG.warning('Cannot observe input %s: %s', path, error)
            for _, _, filt in self.devices.values():
                filt.on_panel = (lambda: self.bridge.call('TogglePanel')) if self.bridge.available else None
                filt.configure(self.settings)
        else:
            for path in list(self.observers): self.detach_observer(path)
            self.ctrl_tap.reset()
            self._cancel_ctrl()
            if self.keyboard:
                self.keyboard.close()
                self.keyboard = self.actions = None
        with open('/proc/self/stat') as stream:
            start = stream.read().rsplit(')', 1)[1].split()[19]
        state = {'pid': os.getpid(), 'processStart': start, 'active': active,
                 'devices': list(self.devices), 'inputReady': active and bool(self.devices),
                 'shellIntegration': self.bridge.available, 'lastError': self.last_error}
        controls = any(has_control_key(device, self.evdev.ecodes) for device in
                       list(self.observers.values()) + [item[0] for item in self.devices.values()])
        state['ctrlPanelEnabled'] = bool(self.settings.get('ctrl-panel-enabled'))
        state['ctrlPanelReady'] = self._ctrl_enabled and controls
        state['ctrlPanelError'] = (None if not state['ctrlPanelEnabled'] or state['ctrlPanelReady']
            else '当前会话已暂停、停用或未解锁' if not active
            else 'GNOME 扩展未连接' if not self.bridge.available
            else _ctrl_access_error())
        os.makedirs(runtime_directory(), mode=0o700, exist_ok=True)
        temporary = status_path() + '.tmp'
        with open(temporary, 'w') as stream: json.dump(state, stream)
        os.replace(temporary, status_path())

    def run(self):
        logging.basicConfig(level=logging.INFO)
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda *_: setattr(self, 'stopping', True))
        next_refresh = 0
        try:
            while not self.stopping:
                self._dispatch_pending()
                if time.monotonic() >= next_refresh:
                    self.refresh()
                    next_refresh = time.monotonic() + 0.5
                if self.selector.select(0.03):
                    self._read_input()
        finally:
            for path in list(self.devices): self.detach(path)
            for path in list(self.observers): self.detach_observer(path)
            if self.keyboard: self.keyboard.close()
            for connection in self._ctrl_settings_signals:
                if connection is not None: self.settings._settings.disconnect(connection)
            for subscription in self._session_subscriptions:
                self.system_bus.signal_unsubscribe(subscription)
            self.selector.close()
            try: os.unlink(status_path())
            except OSError: pass
        return 0
