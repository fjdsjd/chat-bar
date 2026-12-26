"""Keyboard and microphone preferences without starting Qt, Unreal or audio I/O."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, call, patch

from app import game
from app.services import Profiles


C, V, ESC = ord("C"), ord("V"), 0x1B
SHIFT, CTRL, ALT, LWIN, RWIN = 0x10, 0x11, 0x12, 0x5B, 0x5C


class Input:
    """Use the controller's key handling with a synchronous microphone stub."""

    def __init__(self, mode="hold"):
        self.session = Mock()
        self.session.game.pid = 42
        self.settings = {"mic_mode": mode}
        self.done = self.text_open = self.settings_open = self.recording = False
        self.captured = self.record_until = self.utterance = self.epoch = 0
        self.ears = Mock(stream=None)
        self.voice = Mock()
        self.held = set()
        self.cmd = Mock()
        self.record = Mock(side_effect=lambda: setattr(self, "recording", True))
        self.discard = Mock(side_effect=lambda: game.Controller.discard(self))
        self.release = Mock(side_effect=lambda: setattr(self, "recording", False))

    def handle_keys(self, down, focus=True):
        game.Controller.handle_keys(self, down, focus)

    def poll(self, *keys, focus=True):
        self.handle_keys(set(keys), focus)


class InputTests(unittest.TestCase):
    def test_c_opens_text_once_per_press(self):
        ctrl = Input()
        ctrl.poll(C)
        ctrl.poll(C)
        ctrl.poll()
        ctrl.cmd.assert_called_once_with("text")
        ctrl.text_open = False  # editor was closed by the game
        ctrl.poll(C)
        self.assertEqual(ctrl.cmd.call_args_list, [call("text"), call("text")])
        ctrl.record.assert_not_called()

    def test_c_never_toggles_even_at_start_of_pinyin(self):
        ctrl = Input()
        ctrl.poll(C)
        ctrl.poll()
        ctrl.poll(C)  # first letter, before the editor has acknowledged opening
        ctrl.poll()
        game.Controller.bridge(ctrl, 'typing', {'active': True})
        for key in (C, ord('H'), ord('I'), C, V):
            ctrl.poll(key)
            ctrl.poll()
        ctrl.cmd.assert_called_once_with('text')
        self.assertTrue(ctrl.text_open)
        ctrl.record.assert_not_called()
        ctrl.poll(ESC)
        ctrl.cmd.assert_called_with('cancel')
        game.Controller.bridge(ctrl, 'typing', {'active': False})
        self.assertFalse(ctrl.text_open)

    def test_ime_return_keeps_editor_until_native_confirmation(self):
        ctrl = Input()
        ctrl.text_open = True
        for _ in range(6):
            ctrl.poll(13)
        ctrl.poll()
        ctrl.cmd.assert_called_once_with('enter')
        self.assertTrue(ctrl.text_open)
        ctrl.poll(C)
        ctrl.poll()
        ctrl.poll(13)
        self.assertEqual(ctrl.cmd.call_args_list, [call('enter'), call('enter')])
        game.Controller.bridge(ctrl, 'typing', {'active': False})
        ctrl.poll()
        ctrl.poll(13)
        self.assertEqual(ctrl.cmd.call_count, 2)

    def test_focus_loss_invalidates_enter_once(self):
        ctrl = Input()
        ctrl.text_open = True
        ctrl.poll(13)
        ctrl.poll(focus=False)
        ctrl.poll(focus=False)
        ctrl.poll(13)
        self.assertEqual(ctrl.cmd.call_args_list, [call('enter'), call('blur')])

    def test_text_shortcut_wins_over_simultaneous_v_release(self):
        ctrl = Input()
        ctrl.poll(V)
        ctrl.poll(C)
        ctrl.poll(C)
        ctrl.poll()
        self.assertTrue(ctrl.text_open)
        ctrl.discard.assert_called_once_with()
        ctrl.release.assert_not_called()
        self.assertEqual(ctrl.cmd.call_args_list.count(call("text")), 1)

    def test_copy_paste_does_not_close_active_editor(self):
        ctrl = Input()
        game.Controller.bridge(ctrl, "typing", {"active": True})
        ctrl.poll(CTRL, C)
        ctrl.poll(CTRL)
        ctrl.poll(CTRL, V)
        ctrl.poll(V)
        ctrl.poll()
        self.assertTrue(ctrl.text_open)
        ctrl.cmd.assert_not_called()
        ctrl.record.assert_not_called()
        ctrl.release.assert_not_called()

    def test_copy_paste_and_modified_keys_never_start_chat_or_recording(self):
        for modifier in (CTRL, SHIFT, ALT, LWIN, RWIN):
            for key in (C, V):
                with self.subTest(modifier=modifier, key=key):
                    ctrl = Input()
                    ctrl.poll(modifier)
                    ctrl.poll(modifier, key)
                    ctrl.poll(key)  # the modifier came up a frame earlier
                    ctrl.poll()
                    ctrl.cmd.assert_not_called()
                    ctrl.record.assert_not_called()
                    ctrl.release.assert_not_called()

    def test_hold_sends_on_release_once(self):
        ctrl = Input()
        for _ in range(4):
            ctrl.poll(V)
        ctrl.record.assert_called_once_with()
        self.assertTrue(ctrl.recording)
        ctrl.release.assert_not_called()
        ctrl.poll()
        ctrl.poll()
        ctrl.release.assert_called_once_with()
        self.assertFalse(ctrl.recording)
        ctrl.discard.assert_not_called()

    def test_toggle_sends_on_second_press_once(self):
        ctrl = Input("toggle")
        ctrl.poll(V)
        ctrl.poll(V)
        ctrl.poll()
        ctrl.poll()
        self.assertTrue(ctrl.recording)
        ctrl.release.assert_not_called()
        ctrl.poll(V)
        ctrl.release.assert_called_once_with()
        self.assertFalse(ctrl.recording)
        ctrl.poll(V)
        ctrl.poll()
        ctrl.record.assert_called_once_with()
        ctrl.release.assert_called_once_with()
        ctrl.discard.assert_not_called()

    def test_escape_and_loss_of_focus_discard_instead_of_sending(self):
        for mode in ("hold", "toggle"):
            for reason in ("esc", "focus"):
                with self.subTest(mode=mode, reason=reason):
                    ctrl = Input(mode)
                    ctrl.poll(V)
                    if mode == "toggle":
                        ctrl.poll()
                    self.assertTrue(ctrl.recording)
                    if reason == "esc":
                        ctrl.poll(ESC)
                    else:
                        ctrl.poll(focus=False)
                    ctrl.poll()
                    ctrl.discard.assert_called_once_with()
                    ctrl.release.assert_not_called()
                    self.assertFalse(ctrl.recording)

    def test_editing_and_settings_ignore_v_even_if_held_when_closed(self):
        for mode in ("hold", "toggle"):
            for field in ("text_open", "settings_open"):
                with self.subTest(mode=mode, field=field):
                    ctrl = Input(mode)
                    setattr(ctrl, field, True)
                    ctrl.poll(V)
                    setattr(ctrl, field, False)
                    ctrl.poll(V)
                    ctrl.poll()
                    ctrl.cmd.assert_not_called()
                    ctrl.record.assert_not_called()
                    ctrl.release.assert_not_called()

    def test_opening_an_editor_discards_existing_recording(self):
        for event in ("typing", "settings_state"):
            with self.subTest(event=event):
                ctrl = Input("toggle")
                ctrl.poll(V)
                ctrl.poll()
                game.Controller.bridge(ctrl, event, {"active": True})
                ctrl.discard.assert_called_once_with()
                ctrl.ears.stop.assert_called_once_with()
                ctrl.poll(V)
                ctrl.poll()
                ctrl.record.assert_called_once_with()
                ctrl.release.assert_not_called()
                game.Controller.bridge(ctrl, event, {"active": False})
                ctrl.poll(V)
                self.assertTrue(ctrl.recording)

    def test_cancel_invalidates_auto_send_timer(self):
        for mode, prompt in (("hold", "松开 V"), ("toggle", "再按 V")):
            with self.subTest(mode=mode), patch.object(game, "QTimer") as timer:
                ctrl = Input(mode)
                game.Controller.record(ctrl)
                ctrl.ears.begin.assert_called_once_with()
                ctrl.voice.cancel.assert_called_once_with('recording')
                self.assertIn(prompt, ctrl.cmd.call_args.args[1])
                timeout = timer.singleShot.call_args.args[1]
                ctrl.poll(ESC)
                timeout()
                ctrl.release.assert_not_called()
                ctrl.ears.stop.assert_called_once_with()

    def test_return_with_held_key_does_not_start_recording(self):
        for mode in ("hold", "toggle"):
            ctrl = Input(mode)
            ctrl.poll(V)
            ctrl.poll(focus=False)
            ctrl.poll(V)
            ctrl.poll(V)
            ctrl.poll()
            ctrl.record.assert_called_once_with()
            ctrl.release.assert_not_called()
            ctrl.poll(V)
            self.assertTrue(ctrl.recording)
            self.assertEqual(ctrl.record.call_count, 2)

    def test_unplug_during_recording_does_not_leave_a_live_stream(self):
        ctrl = Input()
        ctrl.ears = game.Ears(Mock(asr_ok=True))
        ctrl.ears.stream = Mock()
        ctrl.ears.stream.close.side_effect = OSError("disconnected")
        ctrl.recording = True
        game.Controller.release(ctrl)
        self.assertIsNone(ctrl.ears.stream)
        self.assertFalse(ctrl.recording)
        self.assertEqual(ctrl.cmd.call_args.args[0], "mic")

    def test_focus_loss_invalidates_pending_recognition(self):
        ctrl = Input()
        ctrl.record_until = 1
        ctrl.talk = Mock()
        pending = (ctrl.epoch, ctrl.captured, "stale recognition")
        ctrl.poll(focus=False)
        game.Controller.receive(ctrl, "heard", pending)
        self.assertEqual(ctrl.record_until, 0)
        ctrl.talk.assert_not_called()

    def test_win32_polling_checks_foreground_pid_and_high_key_bit(self):
        ctrl = Input()
        down = set()
        with patch.object(game.win32gui, "GetForegroundWindow", return_value=123), \
                patch.object(game.win32process, "GetWindowThreadProcessId") as owner, \
                patch.object(game.win32api, "GetAsyncKeyState",
                             side_effect=lambda key: 0x8000 if key in down else 1):
            owner.return_value = (1, 42)
            game.Controller.keys(ctrl)
            down = {CTRL, C}
            game.Controller.keys(ctrl)
            down = {CTRL, V}
            game.Controller.keys(ctrl)
            down = set()
            game.Controller.keys(ctrl)
            ctrl.record.assert_not_called()
            ctrl.cmd.assert_not_called()
            down = {V}
            game.Controller.keys(ctrl)
            ctrl.record.assert_called_once_with()
            owner.return_value = (1, 43)
            game.Controller.keys(ctrl)
            down = {C}
            game.Controller.keys(ctrl)
            ctrl.discard.assert_called_once_with()
            ctrl.release.assert_not_called()
            self.assertNotIn(call("text"), ctrl.cmd.call_args_list)


class MicrophoneOptionsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name)
        self.profiles = Profiles(self.directory)

    def test_default_and_legacy_settings_are_hold(self):
        self.assertEqual(self.profiles.cfg["mic_mode"], "hold")
        self.profiles.file.write_text(json.dumps({"volume": 40}), encoding="utf8")
        saved = Profiles(self.directory)
        self.assertEqual(saved.cfg["volume"], 40)
        self.assertEqual(saved.cfg["mic_mode"], "hold")
        self.assertIn("mic_mode=1", game.options_text(saved.cfg).splitlines())

    def test_damaged_mode_on_disk_recovers_without_resetting_other_settings(self):
        self.profiles.file.write_text(json.dumps({"mic_mode": "unknown", "story": False}),
                                      encoding="utf8")
        saved = Profiles(self.directory)
        self.assertEqual(saved.cfg["mic_mode"], "hold")
        self.assertFalse(saved.cfg["story"])

    def test_toggle_then_hold_round_trip_through_native_options_and_disk(self):
        current = self.profiles
        for index, mode in ((2, "toggle"), (1, "hold")):
            fields = dict(line.split("=", 1) for line in game.options_text(current.cfg).splitlines())
            fields["mic_mode"] = str(index)
            raw = "\n".join(f"{k}={v}" for k, v in fields.items())
            name, profile, options = game.parse_options(current.cfg, raw)
            self.assertEqual(options["mic_mode"], mode)
            current.save(name, profile, **options)
            current = Profiles(self.directory)
            self.assertEqual(current.cfg["mic_mode"], mode)
            self.assertIn(f"mic_mode={index}", game.options_text(current.cfg).splitlines())

    def test_invalid_native_mode_is_rejected(self):
        raw = game.options_text(self.profiles.cfg)
        for invalid in ("0", "3", "toggle"):
            with self.subTest(value=invalid), self.assertRaises(ValueError):
                game.parse_options(self.profiles.cfg, raw.replace("mic_mode=1", "mic_mode=" + invalid))

    def test_older_native_options_preserve_selected_mode(self):
        cfg = dict(self.profiles.cfg, mic_mode="toggle")
        legacy = "\n".join(line for line in game.options_text(cfg).splitlines()
                           if not line.startswith("mic_mode="))
        self.assertEqual(game.parse_options(cfg, legacy)[2]["mic_mode"], "toggle")


if __name__ == "__main__":
    unittest.main()
