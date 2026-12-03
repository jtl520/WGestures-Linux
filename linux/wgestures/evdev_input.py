"""Device-independent gesture filtering. Input/output use Linux event triples.

Only the gesture button is withheld. Motion and unrelated buttons keep flowing;
short clicks are replayed once, effective gestures never leak their trigger.
"""
from .gesture import GestureRecognizer

EV_SYN, EV_KEY, EV_REL = 0, 1, 2
SYN_REPORT, SYN_DROPPED = 0, 3
REL_X, REL_Y = 0, 1
BUTTONS = {273: 'right', 274: 'middle', 275: 'x1', 276: 'x2'}


class MouseFilter(object):
    def __init__(self, emit, on_gesture, on_begin=None, on_motion=None, on_panel=None):
        self.emit = emit
        self.on_gesture = on_gesture
        self.on_begin = on_begin or (lambda: {})
        self.on_motion = on_motion or (lambda: None)
        self.on_panel = on_panel
        self.recognizer = GestureRecognizer()
        self.buttons = {'right', 'x1', 'x2'}
        self.active = None
        self.pending_release = False
        self.panel_button = False
        self.forwarded_keys = set()
        self.enabled = True
        self.x = self.y = 0
        self.dx = self.dy = 0
        self.context = {}

    def configure(self, settings):
        self.enabled = settings.get('enabled') and not settings.get('paused')
        self.buttons = set(settings.get('trigger-buttons')) - {'middle'}
        self.middle_panel = settings.get('middle-panel-enabled') and self.on_panel is not None
        self.recognizer.configure(settings.get('direction-mode'), settings.get('start-threshold'),
                                  settings.get('segment-threshold'))

    def forward(self, kind, code, value):
        if kind == EV_KEY:
            if value == 1: self.forwarded_keys.add(code)
            elif value == 0: self.forwarded_keys.discard(code)
        self.emit(kind, code, value)

    def _finish_gesture(self):
        code = self.active
        result = self.recognizer.finish()
        self.active = None
        self.pending_release = False
        if result['effective']:
            self.on_gesture(BUTTONS[code], result, self.context)
        else:
            self.forward(EV_KEY, code, 1)
            self.forward(EV_SYN, SYN_REPORT, 0)
            self.forward(EV_KEY, code, 0)
            self.forward(EV_SYN, SYN_REPORT, 0)
            self.on_gesture(BUTTONS[code], None, self.context)

    def process(self, kind, code, value):
        if kind == EV_SYN and code == SYN_DROPPED:
            # State is no longer trustworthy: caller must ungrab/reopen and resync.
            raise RuntimeError('Input event queue overflow (SYN_DROPPED)')
        if kind == EV_REL:
            if code == REL_X: self.dx += value
            elif code == REL_Y: self.dy += value
        if kind == EV_SYN and code == SYN_REPORT:
            self.x += self.dx
            self.y += self.dy
            moved = self.active is not None and bool(self.dx or self.dy)
            if moved:
                self.recognizer.add_point(self.x, self.y)
            self.dx = self.dy = 0
            self.forward(kind, code, value)
            if moved:
                self.on_motion()
            # Button changes and motion belong to the same kernel report, even
            # when the release precedes REL_X/REL_Y in that report.
            if self.pending_release:
                self._finish_gesture()
            return
        if kind == EV_KEY and code in BUTTONS:
            if self.panel_button and code == 274:
                if value == 0: self.panel_button = False
                return
            if self.active == code:
                if value == 0:
                    self.pending_release = True
                return
            if value == 1 and self.enabled and self.active is None:
                if code == 274 and getattr(self, 'middle_panel', False):
                    self.on_panel()
                    self.panel_button = True
                    return
                if BUTTONS[code] in self.buttons:
                    self.context = self.on_begin() or {}
                    if self.context.get("passthrough"):
                        self.forward(kind, code, value)
                        return
                    self.active = code
                    self.recognizer.begin(self.x, self.y)
                    return
        self.forward(kind, code, value)

    def release(self):
        """Release every virtual pressed key before unplug, pause, error or exit."""
        self.active = None
        self.pending_release = False
        self.panel_button = False
        self.dx = self.dy = 0
        self.recognizer.reset()
        for key in list(self.forwarded_keys):
            self.forward(EV_KEY, key, 0)
        self.forward(EV_SYN, SYN_REPORT, 0)
