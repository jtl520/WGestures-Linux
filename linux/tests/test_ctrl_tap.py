import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from wgestures.ctrl_tap import CtrlTapTracker


class CtrlTapTests(unittest.TestCase):
    def setUp(self):
        self.tracker = CtrlTapTracker((29, 97))

    def key(self, code, value, now, device='keyboard'):
        return self.tracker.key(device, code, value, now)

    def test_both_control_keys_and_consecutive_taps_fire_on_release_only(self):
        for code in (29, 97, 29):
            self.assertFalse(self.key(code, 1, 1))
            self.assertTrue(self.key(code, 0, 1.2))
            self.assertFalse(self.key(code, 0, 1.3))

    def test_long_hold_repeat_and_clock_discontinuity_are_not_taps(self):
        for end in (1.401, 5, .9):
            self.assertFalse(self.key(29, 1, 1))
            self.assertFalse(self.key(29, 0, end))
        for repeat in (1, 2):
            self.key(29, 1, 1)
            self.key(29, repeat, 1.05)
            self.assertFalse(self.key(29, 0, 1.1))

    def test_ctrl_shortcuts_never_fire_for_either_release_order(self):
        for letter in (46, 47, 42, 56, 100, 125):  # C, V, Shift, Alt, AltGr, Super
            for control_first in (True, False):
                self.key(29, 1, 1)
                self.key(letter, 1, 1.05)
                first, second = (29, letter) if control_first else (letter, 29)
                self.assertFalse(self.key(first, 0, 1.1))
                self.assertFalse(self.key(second, 0, 1.15))

    def test_other_key_held_before_ctrl_blocks_tap_even_if_released_first(self):
        self.key(42, 1, 1)
        self.key(29, 1, 1.1)
        self.key(42, 0, 1.15)
        self.assertFalse(self.key(29, 0, 1.2))

    def test_two_controls_and_two_keyboards_do_not_merge(self):
        for second_device, second_code in (('keyboard', 97), ('other-keyboard', 29)):
            self.key(29, 1, 1)
            self.key(second_code, 1, 1.05, second_device)
            self.assertFalse(self.key(29, 0, 1.1))
            self.assertFalse(self.key(second_code, 0, 1.15, second_device))

    def test_mouse_button_before_or_during_ctrl_prevents_a_tap(self):
        for mouse_first in (True, False):
            if mouse_first: self.key(272, 1, 1, 'mouse')
            self.key(29, 1, 1.05)
            if not mouse_first: self.key(272, 1, 1.1, 'mouse')
            self.key(272, 0, 1.15, 'mouse')
            self.assertFalse(self.key(29, 0, 1.2))

    def test_wheel_or_injection_cancels_without_forgetting_held_keys(self):
        for cancel in (self.tracker.wheel, self.tracker.cancel):
            self.key(29, 1, 1)
            cancel()
            self.assertIn(('keyboard', 29), self.tracker.down)
            self.assertFalse(self.key(29, 0, 1.2))

    def test_initial_state_hotplug_and_overflow_never_create_a_tap(self):
        self.tracker.reset_device('keyboard', (29,))
        self.assertFalse(self.key(29, 0, 1))
        self.key(29, 1, 2)
        self.tracker.reset_device('other-keyboard', (42,))
        self.key(42, 0, 2.05, 'other-keyboard')
        self.assertFalse(self.key(29, 0, 2.1))
        self.key(29, 1, 3)
        self.tracker.remove_device('keyboard')
        self.assertFalse(self.key(29, 0, 3.1))
        self.key(29, 1, 4)
        self.tracker.reset()
        self.assertFalse(self.key(29, 0, 4.1))

    def test_cross_keyboard_chord_cancels_the_candidate(self):
        self.key(29, 1, 1)
        self.key(46, 1, 1.05, 'second')
        self.key(46, 0, 1.1, 'second')
        self.assertFalse(self.key(29, 0, 1.2))


if __name__ == '__main__':
    unittest.main()
