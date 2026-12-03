#!/usr/bin/env python3
"""Isolated Wayland input receiver used by gnome-capability-smoke.js."""
import json
import sys
import gi
gi.require_version('Gtk', '3.0')
from gi.repository import Gtk, Gdk

window = Gtk.Window(title='CrossGestures capability fixture')
window.set_wmclass('crossgestures-fixture', 'CrossGesturesFixture')
window.set_default_size(600, 400)
area = Gtk.DrawingArea()
area.set_can_focus(True)
window.add(area)
window.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK |
                  Gdk.EventMask.KEY_PRESS_MASK | Gdk.EventMask.KEY_RELEASE_MASK)

def record(_widget, event):
    if event.type in (Gdk.EventType.BUTTON_PRESS, Gdk.EventType.BUTTON_RELEASE):
        value = {'type': 'button', 'press': event.type == Gdk.EventType.BUTTON_PRESS, 'button': event.button}
    else:
        value = {'type': 'key', 'press': event.type == Gdk.EventType.KEY_PRESS,
                 'key': Gdk.keyval_name(event.keyval)}
    with open(sys.argv[1], 'a') as stream:
        stream.write(json.dumps(value) + '\n')
    return True

for signal in ('button-press-event', 'button-release-event', 'key-press-event', 'key-release-event'):
    window.connect(signal, record)
area.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK |
                Gdk.EventMask.KEY_PRESS_MASK | Gdk.EventMask.KEY_RELEASE_MASK)
for signal in ('button-press-event', 'button-release-event', 'key-press-event', 'key-release-event'):
    area.connect(signal, record)
window.connect('destroy', Gtk.main_quit)
window.show_all()
area.grab_focus()
Gtk.main()
