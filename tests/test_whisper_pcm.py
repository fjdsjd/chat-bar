"""Exercise the real PCM processor and playback callback without opening audio devices."""

import threading
import unittest
from unittest.mock import Mock

import numpy as np

from app import pcm


def tone(rate, hz, frames):
    return (12000 * np.sin((2 * np.pi * hz / rate) * np.arange(frames))).astype("<i2")


class Driver:
    """PortAudio requests frames. Each frame contains one or two int16 samples."""

    class CallbackAbort(Exception):
        pass

    class CallbackStop(Exception):
        pass

    def __init__(self):
        self.device = Mock()
        self.RawOutputStream = Mock(return_value=self.device)
        self.blocks = []

    def render(self, frames, underflow=False):
        options = self.RawOutputStream.call_args.kwargs
        data = np.full((frames, options["channels"]), -1, dtype="<i2")
        try:
            options["callback"](memoryview(data).cast("B"), frames, None,
                                Mock(output_underflow=underflow))
        except self.CallbackStop:
            options["finished_callback"]()
        finally:
            self.blocks.append(data)
        return data


class WhisperTests(unittest.TestCase):
    def test_only_the_selected_ear_has_a_signal(self):
        for rate in (24000, 32000, 48000):
            with self.subTest(rate=rate):
                signal = tone(rate, 400, rate // 20)
                left = pcm.whisper_pcm(signal, "left")
                right = pcm.whisper_pcm(signal, "right")
                self.assertEqual(left.shape, (len(signal), 2))
                self.assertEqual(left.dtype, np.int16)
                np.testing.assert_array_equal(left, right[:, ::-1])
                near, far = np.linalg.norm(left.astype(float), axis=0)
                self.assertAlmostEqual(near / np.linalg.norm(signal.astype(float)), .7, delta=.02)
                self.assertEqual(far, 0)
                self.assertFalse(right[:,0].any())

    def test_tiny_chunks_and_extremes_never_bleed_into_the_other_ear(self):
        signal = np.arange(-32768,32768,dtype=np.int16)
        for ear in ("left","right"):
            with self.subTest(ear=ear):
                whole = pcm.whisper_pcm(signal,ear)
                self.assertFalse(whole[:,int(ear=="left")].any())
                chunks = np.split(signal,[1,2,2,5,14,21,69,70,511,1023,2047])
                parts = [pcm.whisper_pcm(chunk,ear) for chunk in chunks]
                np.testing.assert_array_equal(np.concatenate(parts),whole)


class PlaybackTests(unittest.TestCase):
    def open_stream(self, rate, **options):
        driver = Driver()
        playback = pcm.Playback(rate, threading.Event(), driver=driver, **options)
        self.addCleanup(playback.close)
        config = driver.RawOutputStream.call_args.kwargs
        self.assertEqual((config["samplerate"], config["dtype"]), (rate, "int16"))
        self.assertEqual(config["channels"], 2 if options.get("ear") else 1)

        def pump(timeout):
            driver.render(37)
            return playback.finished.is_set()

        playback.finished.wait = Mock(side_effect=pump)
        return playback, driver

    def test_unselected_output_is_still_bit_exact_mono(self):
        signal = np.array([-32768, -1, 0, 1, 32767], dtype="<i2")
        for options in ({}, {"ear": None}):
            with self.subTest(options=options):
                output, driver = self.open_stream(32000, **options)
                output.add(signal.tobytes(), 1)
                np.testing.assert_array_equal(driver.render(len(signal))[:, 0], signal)

    def test_stereo_duration_offset_order_and_final_padding(self):
        rate = 48000
        output, driver = self.open_stream(rate, ear="right")
        signal = np.r_[np.zeros(23, dtype="<i2"), tone(rate, 600, 457)]
        chunks = np.split(signal, [7, 25, 81, 199])
        for i, chunk in enumerate(chunks):
            # Alternating source gain must preserve the channel and duration.
            factor = 2 if i % 2 else 1
            output.add((chunk * factor).tobytes(), 1 / factor)
        driver.device.start.assert_called_once_with()
        self.assertEqual((output.frames, output.chunks), (480, len(chunks)))
        self.assertEqual(output.frames / rate, .01)
        self.assertEqual(output.signal_offset, 24 / rate)
        driver.render(19)
        driver.render(117)
        output.drain()
        self.assertTrue(output.finished.is_set())
        self.assertEqual(output.gaps, 0)
        actual = np.concatenate(driver.blocks)
        expected = pcm.whisper_pcm(signal, "right")
        np.testing.assert_array_equal(actual[:480], expected)
        self.assertGreater(len(actual), 480)
        self.assertFalse(actual[480:].any())

    def test_starvation_counts_silent_frames_once_and_resumes(self):
        output, driver = self.open_stream(32000, ear="left")
        signal = tone(32000, 1200, 120)
        output.add(signal[:50].tobytes(), 1)
        head = driver.render(80, underflow=True)
        self.assertFalse(head[50:].any())
        self.assertEqual((output.gaps, output.underflows), (30, 1))
        output.add(signal[50:].tobytes(), 1)
        tail = driver.render(70)
        self.assertEqual(output.frames, len(signal))
        np.testing.assert_array_equal(np.vstack([head[:50], tail]),
                                      pcm.whisper_pcm(signal, "left"))

    def test_live_gain_ramps_by_frame_and_mutes_both_ears(self):
        rate = 32000
        output, driver = self.open_stream(rate, ear="right")
        signal = tone(rate, 440, 640)
        reference = pcm.whisper_pcm(signal, "right").astype(float)
        output.live_gain = lambda: gain
        output.add(signal.tobytes(), 1)
        gain = .8
        driver.render(160)
        gain = .4
        driver.render(320)
        gain = 0
        driver.render(160)
        actual = np.concatenate(driver.blocks)
        # One 5 ms ramp shared by the two ears, even for audio queued before the change.
        envelope = np.r_[np.full(160, .8), np.linspace(.8, .4, rate // 200), np.full(160, .4)]
        np.testing.assert_allclose(actual[:480], reference[:480] * envelope[:, None], atol=1)
        self.assertFalse(actual[480:].any())

    def test_cancel_rejects_new_chunks_and_clears_both_output_channels(self):
        output, driver = self.open_stream(32000, ear="left")
        raw = tone(32000, 400, 256).tobytes()
        output.add(raw, 1)
        np.testing.assert_array_equal(driver.render(100).any(axis=0), [True,False])
        output.stop.set()
        output.add(raw, 1)
        with self.assertRaises(Driver.CallbackAbort):
            driver.render(100)
        self.assertFalse(driver.blocks[-1].any())
        self.assertEqual((output.frames, output.chunks), (256, 1))
        self.doCleanups()
        driver.device.abort.assert_called_once_with()
        driver.device.close.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
