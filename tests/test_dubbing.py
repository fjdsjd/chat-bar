"""Check pairing through the controller's asynchronous Unreal display handshake."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch,call
from app.game import Controller
from brain import VoiceLine


class Dubbing(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        c=self.c=Mock()
        c.run=Path(tmp.name)
        c.lang='zh'
        c.spoken='ja'
        c.recording=c.dev=c.done=False
        c.voice.enabled=True
        c.epoch=c.utterance=c.serial=0
        c.inflight=1
        c.history=[]
        c.lines={}
        c.waiting={}
        c.active_id=7
        c.brain.last_error=''
        c.brain.last_stats={'source':'model','api':[{'finish':'stop'}]}
        c.speak=lambda *a:Controller.speak(c,*a)
        self.line=VoiceLine('你猜猜呀。','当ててみてね。','ja')
        self.expression={'pitch':.2,'ending':-.3}

    def submit(self,task,token,line):
        Controller.receive(self.c,'answer',(0,task,token,'key',line,'',self.expression,.89,
                                            self.c.brain.last_stats))

    def test_metadata_survives_display_handshake_without_chat_text(self):
        c=self.c
        c.brain.story.return_value=self.line
        c.brain.last_delivery=self.expression
        c.notice.emit.side_effect=lambda event,args:Controller.receive(c,event,args)
        with patch('app.game.thread',side_effect=lambda fn:fn()):
            Controller.ask(c,'story','key',7)
        event=c.log.call_args
        self.assertEqual(event.args,('inference',))
        self.assertEqual(event.kwargs['story_id'],7)
        self.assertEqual(event.kwargs['api'],[{'finish':'stop'}])
        self.assertTrue(event.kwargs['paired'])
        self.assertEqual(event.kwargs['source'],'model')
        self.assertNotIn(str(self.line),str(event))
        self.assertNotIn(self.line.spoken,str(event))
        Controller.bridge(c,'story_play',dict(id=7))
        Controller.bridge(c,'story_cancel',dict(id=7))
        c.voice.cancel.assert_called_once_with('story_cancel')
        outcome=dict(phase='playing',reason='story_cancel',started=True,order=1)
        Controller.receive(c,'speech_cancelled',outcome)
        c.log.assert_called_with('speech_cancelled',**outcome)

    def test_translation_records_failure_and_ignores_late_audio(self):
        c=self.c
        with patch('app.game.thread',side_effect=lambda fn:fn()):
            c.brain.translate.return_value='こんにちは。'
            c.speak('你好。',self.expression)
            event=c.notice.emit.call_args.args
            c.utterance+=1
            Controller.receive(c,*event)
            self.assertFalse(c.log.call_args.kwargs['current'])
            c.brain.translate.return_value=''
            c.brain.last_error='模型输出达到长度上限'
            c.brain.last_stats={'source':'rejected','api':[{'finish':'length'}]}
            c.speak('你好。',self.expression)
            Controller.receive(c,*c.notice.emit.call_args.args)
            c.log.assert_called_with('translation_failed',ticket=3,current=True,
                                     error=c.brain.last_error,**c.brain.last_stats)
            c.voice.say.assert_not_called()

    def test_pair_remains_private_until_chat_display(self):
        c=self.c
        self.submit('chat',None,self.line)
        c.voice.say.assert_not_called()
        self.assertEqual(c.cmd.call_args_list,[call('thinking','0'),call('line','1\n你猜猜呀。')])
        self.submit('taunt',None,VoiceLine('干杯！','乾杯！','ja'))
        Controller.bridge(c,'chat_play',dict(id=1))
        c.voice.say.assert_called_once_with('当ててみてね。','ja',self.expression,'')
        Controller.bridge(c,'chat_play',dict(id=2))
        c.voice.say.assert_called_with('乾杯！','ja',self.expression,'')
        c.brain.translate.assert_not_called()

    def test_story_keeps_dub_while_subtitle_is_cleaned(self):
        c=self.c
        self.submit('story',7,self.line)
        self.assertEqual((c.run/'story-7.txt').read_text('utf8').splitlines()[0],str(self.line))
        Controller.bridge(c,'story_play',dict(id=7))
        c.voice.say.assert_called_once_with(self.line.spoken,'ja',self.expression,'key')
        c.brain.translate.assert_not_called()

    def test_cancelled_story_does_not_speak(self):
        self.submit('story',7,self.line)
        Controller.bridge(self.c,'story_cancel',dict(id=7))
        Controller.bridge(self.c,'story_play',dict(id=7))
        self.c.voice.say.assert_not_called()

    def test_stale_pair_and_unpaired_fall_back_to_translation(self):
        c=self.c
        with patch('app.game.thread',side_effect=lambda fn:fn()):
            c.brain.translate.return_value='こんにちは！'
            for value in ('你好！',VoiceLine('你好！','oops','zh')):
                c.speak(value,{},'')
            self.assertEqual(c.brain.translate.call_count,2)
            c.spoken='zh'
            c.speak(self.line,{},'')
            c.voice.say.assert_called_once_with(self.line,'zh',{},'')
            c.recording=True
            c.speak(self.line,{},'')
            self.assertEqual(c.voice.say.call_count,1)
