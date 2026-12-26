"""Checks for Japanese semantic EOS before any audio reaches playback."""
import unittest
from voice.gsv_guard import speech_floor


class CoverageTests(unittest.TestCase):
    def test_pause_followed_by_body(self):
        for pause in ('、','，','…','… ','、…'):
            phrase='ふふ'+pause+'始めようね。'
            self.assertEqual(speech_floor('ja',20,phrase,streaming=True),34)
            self.assertEqual(speech_floor('ja',20,phrase),34)
            self.assertLess(19,speech_floor('ja',20,phrase,streaming=True))

    def test_short_reaction_and_mandarin(self):
        self.assertEqual(speech_floor('ja',6,'ふふ。',streaming=True),10)
        self.assertEqual(speech_floor('zh',35,'呵呵，开始啦。',streaming=True),5)
        self.assertEqual(speech_floor('ja',2,'え？'),5)

    def test_stream_startup_bounds(self):
        self.assertEqual(speech_floor('ja',52,'今日はいい天気だね。',streaming=True),24)
        text='ねえ、今日はいい天気だね。'
        self.assertEqual(speech_floor('ja',52,text,streaming=True),48)
        self.assertEqual(speech_floor('ja',52,text,streaming=True,dense=True),72)
        self.assertEqual(speech_floor('ja',52,text),72)
