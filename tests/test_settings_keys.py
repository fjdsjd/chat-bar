"""The settings editor owns normal keyboard input while its window has focus."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call

from app.game import Controller


class SettingsKeysTests(unittest.TestCase):
    def setUp(self):
        self.ctrl = SimpleNamespace(settings_open=True, text_open=False, held=set(),
                                    settings={}, cmd=Mock(), recording=False, record_until=0,
                                    record=Mock(), release=Mock())

    def poll(self, *keys, focus=True):
        Controller.handle_keys(self.ctrl, set(keys), focus)

    def test_native_editing_and_modified_keys_emit_no_commands(self):
        for chord in [(17, ord('V')), (ord('V'),), (17, ord('C')), (ord('C'),),
                      (17, ord('A')), (8,), (46,), (37,), (39,), (16, 45), (17, 13)]:
            self.poll(*chord)
            self.poll()
        self.ctrl.cmd.assert_not_called()
        self.ctrl.record.assert_not_called()
        self.ctrl.release.assert_not_called()

    def test_blur_and_resume_are_edges_and_ignore_keys_held_on_return(self):
        self.poll(focus=False)
        self.poll(focus=False)
        self.poll(13)
        self.poll(13)
        self.poll()
        self.assertEqual(self.ctrl.cmd.call_args_list, [call('blur'), call('resume')])
        self.poll(13)
        self.poll(13)
        self.poll()
        self.poll(27)
        self.poll(27)
        self.assertEqual(self.ctrl.cmd.call_args_list,
                         [call('blur'), call('resume'), call('enter'), call('cancel')])

    def test_no_resume_after_settings_closed_in_background(self):
        self.poll(focus=False)
        self.ctrl.settings_open = False
        self.poll(ord('V'))
        self.poll()
        self.ctrl.cmd.assert_called_once_with('blur')
        self.ctrl.record.assert_not_called()


if __name__ == '__main__':
    unittest.main()
