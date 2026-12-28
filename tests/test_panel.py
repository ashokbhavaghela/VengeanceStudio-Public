import unittest
from threading import Event
from unittest.mock import patch

from scripts.approval import ask
from scripts.decision_panel import Panel, _current, check_open, single_window


class PanelTests(unittest.TestCase):
    def test_window_scope_and_close(self):
        @single_window
        def check():
            panel = _current.get()
            self.assertIsNotNone(panel)
            panel.close()
            with self.assertRaises(ValueError):
                check_open()
            with self.assertRaises(ValueError):
                ask('test', '', '')
            return panel

        with patch('scripts.approval.subprocess.run', side_effect=AssertionError):
            self.assertIsNot(check(), check())
        self.assertIsNone(_current.get())

    def test_display_failure_stops_without_retry(self):
        @single_window
        def check():
            ask('test', 'test', 'test')

        with patch.object(Panel, '_display', return_value=None), \
             patch('scripts.approval.subprocess.run', side_effect=AssertionError):
            with self.assertRaises(ValueError):
                check()

    def test_late_timer_cannot_enable_new_request(self):
        panel = Panel()
        panel.pending = Event()
        self.assertFalse(panel._enable(Event()))
        panel.close()
        self.assertFalse(panel._enable(panel.pending))
        panel._clicked(None)
        self.assertFalse(panel.pending.is_set())

    def test_disabled_button(self):
        panel = Panel()
        panel.pending = Event()
        class Disabled:
            def get_sensitive(self):
                return False
        panel._clicked(Disabled())
        self.assertFalse(panel.pending.is_set())
