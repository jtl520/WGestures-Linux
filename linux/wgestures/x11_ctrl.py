"""Non-grabbing XInput2 observer for the isolated Ctrl panel shortcut.

Raw events leave the application's normal key/button stream untouched. Only
held key identities and a tap timestamp are kept; no typed text is recorded.
"""
import struct
import time

from Xlib import X, XK, Xatom
from Xlib.ext import ge, xinput

from .ctrl_tap import CtrlTapTracker


class X11CtrlObserver(object):
    # GenericEvent has already removed the ten-byte XI2 event header. The
    # remaining RawEvent header is device, time, detail, source, mask length,
    # flags and padding. Trailing valuator values are not needed here.
    # https://cgit.freedesktop.org/xorg/proto/inputproto/tree/specs/XI2proto.txt
    _RAW_HEADER = struct.Struct("=HIIHHII")
    _BUTTON_OFFSET = 0x10000

    def __init__(self, connection, allowed, on_tap):
        self.display = connection
        self.root = connection.screen().root
        self.allowed = allowed
        self.on_tap = on_tap
        info = connection.query_extension(xinput.extname)
        if not info or not info.present:
            raise RuntimeError("Ctrl 面板入口需要 XInput 2.1；当前 X11 未提供该扩展")
        self.opcode = info.major_opcode
        version = xinput.XIQueryVersion(display=connection.display,
            opcode=self.opcode, major_version=2, minor_version=1)
        if (version.major_version, version.minor_version) < (2, 1):
            raise RuntimeError("Ctrl 面板入口需要 XInput 2.1 或更高版本")
        # XI2 timestamps are unsigned 32-bit milliseconds. Keep subtraction
        # integral: float seconds can reject an exact 400 ms tap, and plain
        # subtraction rejects valid taps across the server's timestamp wrap.
        self.tracker = CtrlTapTracker(self._ctrl_codes(),
            clock=lambda: int(time.monotonic() * 1000), max_duration=400,
            timestamp_modulus=1 << 32)
        self.ignored_sources = set()
        self.scroll_axes = {}
        self._sync_pending = 0
        self._sync_epoch = 0
        self._sync_atom = connection.intern_atom("_CROSSGESTURES_CTRL_EPOCH")
        self._sync_window = self.root.create_window(-1, -1, 1, 1, 0,
            X.CopyFromParent, X.InputOnly, X.CopyFromParent,
            event_mask=X.PropertyChangeMask)
        try:
            self._refresh_devices()
            self.synchronize()
            mask = (xinput.RawKeyPressMask | xinput.RawKeyReleaseMask |
                    xinput.RawButtonPressMask | xinput.RawButtonReleaseMask |
                    xinput.RawMotionMask)
            self.root.xinput_select_events([
                (xinput.AllMasterDevices, mask),
                (xinput.AllDevices, xinput.HierarchyChangedMask)])
            connection.sync()
        except Exception:
            try:
                self.close()
            except Exception:
                pass
            raise

    def _ctrl_codes(self):
        return {self.display.keysym_to_keycode(XK.string_to_keysym(name))
                for name in ("Control_L", "Control_R")} - {0}

    def _refresh_devices(self):
        self.ignored_sources.clear()
        self.scroll_axes.clear()
        for device in self.display.xinput_query_device(xinput.AllDevices).devices:
            name = device.name
            if "XTEST" in name or name.startswith("CrossGestures virtual "):
                self.ignored_sources.add(device.deviceid)
            self.scroll_axes[device.deviceid] = {
                item.number for item in device.classes if item.type == xinput.ScrollClass}

    def synchronize(self):
        """Reject queued old input and sample keys held at the new boundary."""
        self.tracker.reset()
        # PropertyNotify is ordered with raw input on this X11 connection.
        # Until every pending marker arrives, raw input belongs to an earlier
        # settings/session epoch. No normal keyboard or mouse event is removed.
        # Unlike a time/serial comparison this also survives server wraparound.
        self._sync_pending += 1
        self._sync_epoch = (self._sync_epoch + 1) & 0xffffffff
        self._sync_window.change_property(self._sync_atom, Xatom.CARDINAL, 32,
            [self._sync_epoch])
        keys = self.display.query_keymap()
        self.tracker.reset_device("initial-keys", [code for code in range(256)
            if keys[code // 8] & (1 << (code % 8))])
        # XI2 button state also covers side buttons that core QueryPointer's
        # five-button modifier mask cannot represent.
        buttons = set()
        for device in self.display.xinput_query_device(xinput.AllMasterDevices).devices:
            for item in device.classes:
                if item.type == xinput.ButtonClass:
                    buttons.update(self._BUTTON_OFFSET + index + 1
                        for index in range(len(item.state)) if item.state[index])
        self.tracker.reset_device("initial-buttons", buttons)

    def cancel(self):
        self.tracker.cancel()

    def handle(self, event):
        if (event.type == X.PropertyNotify and
                getattr(event.window, "id", event.window) == self._sync_window.id and
                event.atom == self._sync_atom and not getattr(event, "send_event", False)):
            self._sync_pending = max(0, self._sync_pending - 1)
            return True
        if event.type == X.MappingNotify:
            self.display.refresh_keyboard_mapping(event)
            self.tracker.ctrl_keys = frozenset(self._ctrl_codes())
            self.synchronize()
            return False
        if event.type != ge.GenericEventCode or event.extension != self.opcode:
            return False
        if event.evtype == xinput.HierarchyChanged:
            self._refresh_devices()
            self.synchronize()
            return True
        if event.evtype not in (xinput.RawKeyPress, xinput.RawKeyRelease,
                xinput.RawButtonPress, xinput.RawButtonRelease, xinput.RawMotion):
            return False
        if self._sync_pending:
            return True
        data = event.data
        if not isinstance(data, bytes) or len(data) < self._RAW_HEADER.size:
            self.tracker.cancel()
            return True
        _, timestamp, code, source, mask_length, flags, _ = self._RAW_HEADER.unpack_from(data)
        if getattr(event, "send_event", False):
            self.tracker.cancel()
            return True
        synthetic = source in self.ignored_sources
        if event.evtype == xinput.RawMotion:
            mask = data[self._RAW_HEADER.size:self._RAW_HEADER.size + mask_length * 4]
            if synthetic or any(axis // 8 < len(mask) and mask[axis // 8] & (1 << (axis % 8))
                   for axis in self.scroll_axes.get(source, ())):
                self.tracker.wheel()
            return True
        pressed = event.evtype in (xinput.RawKeyPress, xinput.RawButtonPress)
        button = event.evtype in (xinput.RawButtonPress, xinput.RawButtonRelease)
        initial = "initial-buttons" if button else "initial-keys"
        if button:
            code += self._BUTTON_OFFSET
        if not pressed and (initial, code) in self.tracker.down:
            self.tracker.key(initial, code, 0, now=timestamp)
        value = 2 if pressed and flags & xinput.KeyRepeat else int(pressed)
        triggered = self.tracker.key(source, code, value, now=timestamp)
        # Remember injected held keys too, so a real Ctrl cannot count as
        # "alone" while one is down. They never start/finish an eligible tap.
        if synthetic or not self.allowed():
            self.tracker.cancel()
        elif triggered:
            self.on_tap()
        return True

    def close(self):
        self.tracker.reset()
        self.root.xinput_select_events([
            (xinput.AllMasterDevices, 0), (xinput.AllDevices, 0)])
        self._sync_window.destroy()
        self.display.flush()
