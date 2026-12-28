"""One GTK window per render. Every question waits for its own explicit click."""
from contextvars import ContextVar
from functools import wraps
from queue import Empty, Queue
from threading import Event, Thread

_current = ContextVar('decision_panel', default=None)


def single_window(fn):
    @wraps(fn)
    def run(*args, **kwargs):
        panel = Panel()
        token = _current.set(panel)
        try:
            return fn(*args, **kwargs)
        finally:
            _current.reset(token)
            panel.close()
    return run


def current_panel():
    return _current.get()


def check_open():
    panel = current_panel()
    if panel is not None and panel.closed.is_set():
        raise ValueError('વિન્ડો બંધ થઈ. કામ અટક્યું. ફેરફાર માટે ચેટમાં જણાવો.')


class Panel:
    def __init__(self):
        self.closed = Event()
        self.requests = Queue()
        self.thread = None
        self.pending = None
        self.number = 0
        self.error = None

    def question(self, step, advice, detail):
        check_open()
        reply = Event()
        self.requests.put((step, advice, detail, reply))
        if self.thread is None:
            self.thread = Thread(target=self._display, daemon=True)
            self.thread.start()
        while not reply.wait(0.08):
            if self.closed.is_set() or not self.thread.is_alive():
                if self.error is not None:
                    raise ValueError(f'{step} માટે વિન્ડો ખૂલી શકી નથી. કામ અટક્યું.') from self.error
                raise ValueError(f'{step} માટે મંજૂરી મળી નથી. કામ અટક્યું.')
        check_open()

    def close(self):
        self.closed.set()
        if self.thread is not None:
            self.thread.join(timeout=1)

    def _display(self):
        try:
            import gi
            gi.require_version('Gtk', '3.0')
            from gi.repository import GLib, Gtk
            if not Gtk.init_check()[0]:
                raise ValueError('Desktop unavailable')
            self._build(Gtk)
            GLib.timeout_add(60, self._poll)
            Gtk.main()
        except Exception as exc:
            self.error = exc
        finally:
            self.closed.set()

    def _build(self, Gtk):
        self.window = Gtk.Window(title='Vengeance Studio')
        self.window.set_default_size(510, 310)
        self.window.set_border_width(18)
        self.window.connect('destroy', lambda *_: self.closed.set())
        self.window.connect('key-press-event', self._key)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.window.add(box)
        self.title = Gtk.Label(xalign=0)
        self.advice = Gtk.Label(xalign=0)
        self.advice.set_line_wrap(True)
        box.pack_start(self.title, False, False, 0)
        box.pack_start(self.advice, False, False, 0)
        self.scroll = Gtk.ScrolledWindow()
        text = Gtk.TextView(editable=False, cursor_visible=False, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        self.detail = text.get_buffer()
        self.scroll.add(text)
        box.pack_start(self.scroll, True, True, 0)
        buttons = Gtk.Box(spacing=12)
        self.stop = Gtk.Button(label='અટકો')
        self.ok = Gtk.Button(label='ફાઇનલ બનાવો')
        self.ok.set_sensitive(False)
        self.stop.connect('clicked', lambda *_: self.window.destroy())
        self.ok.connect('clicked', self._clicked)
        buttons.pack_start(self.stop, False, False, 0)
        buttons.pack_end(self.ok, False, False, 0)
        box.pack_end(buttons, False, False, 0)

    def _key(self, window, event):
        from gi.repository import Gdk
        if event.keyval == Gdk.KEY_Escape:
            window.destroy()
            return True
        return event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter)

    def _poll(self):
        from gi.repository import Gtk
        if self.closed.is_set():
            self.window.destroy()
            Gtk.main_quit()
            return False
        if self.pending is None:
            try:
                request = self.requests.get_nowait()
            except Empty:
                return True
            try:
                self._show(*request)
            except Exception as exc:
                self.error = exc
                self.closed.set()
        return True

    def _set_content(self, step, advice, detail):
        self.number += 1
        self.title.set_text(f'{self.number}  ·  {step}')
        self.advice.set_text(advice)
        self.detail.set_text(str(detail))
        self.scroll.get_vadjustment().set_value(0)
        self.ok.set_sensitive(False)

    def _show(self, step, advice, detail, reply):
        from gi.repository import GLib, Gtk
        self.pending = reply
        self._set_content(step, advice, detail)
        if not self.window.get_visible():
            self.window.show_all()
        self.stop.grab_focus()
        # A second click intended for the preceding step must not carry over.
        delay = Gtk.Settings.get_default().get_property('gtk-double-click-time')
        GLib.timeout_add(max(400, delay), self._enable, reply)

    def _enable(self, reply):
        if not self.closed.is_set() and self.pending is reply:
            self.ok.set_sensitive(True)
        return False

    def _clicked(self, button):
        if self.closed.is_set() or self.pending is None or not button.get_sensitive():
            return
        button.set_sensitive(False)
        self.stop.grab_focus()
        self.advice.set_text('કામ ચાલુ છે…')
        self.detail.set_text('')
        reply, self.pending = self.pending, None
        reply.set()
