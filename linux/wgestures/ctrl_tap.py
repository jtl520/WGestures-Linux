"""Recognize an isolated Ctrl tap without consuming or replaying any input.

Only currently held key identities and one candidate timestamp are retained.
Device identities keep two keyboards (or two Ctrl keys) from looking like one
tap. Callers resynchronize held keys after startup, overflow and hotplug.
"""
import time


class CtrlTapTracker(object):
    def __init__(self, ctrl_keys, clock=time.monotonic, max_duration=0.4,
                 timestamp_modulus=None):
        # clock/now, max_duration and the optional wrapping counter modulus
        # must use the same units. Non-wrapping callers retain seconds.
        self.ctrl_keys = frozenset(ctrl_keys)
        self.clock = clock
        self.max_duration = max_duration
        self.timestamp_modulus = timestamp_modulus
        self._down = set()
        self._candidate = None

    @property
    def down(self):
        return frozenset(self._down)

    def cancel(self):
        self._candidate = None

    def wheel(self):
        self.cancel()

    def reset(self):
        self.cancel()
        self._down.clear()

    def reset_device(self, device, pressed=()):
        self.cancel()
        self._down = {key for key in self._down if key[0] != device}
        self._down.update((device, code) for code in pressed)

    def remove_device(self, device):
        self.reset_device(device)

    def key(self, device, code, value, now=None):
        """Return True once on an eligible release; value is 0/1/2 (up/down/repeat)."""
        identity = (device, code)
        now = self.clock() if now is None else now
        if value == 1:
            clean = not self._down and code in self.ctrl_keys
            self.cancel()
            self._down.add(identity)
            if clean:
                self._candidate = (identity, now)
        elif value == 2:
            self.cancel()
            self._down.add(identity)
        elif value == 0:
            candidate = self._candidate
            self.cancel()
            was_down = identity in self._down
            self._down.discard(identity)
            if candidate and candidate[0] == identity and was_down and not self._down:
                duration = now - candidate[1]
                if self.timestamp_modulus is not None:
                    duration %= self.timestamp_modulus
                return 0 <= duration <= self.max_duration
        else:
            self.cancel()
        return False
