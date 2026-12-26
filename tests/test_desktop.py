import base64,json,tempfile,unittest,wave,shutil
from unittest.mock import patch
from pathlib import Path
import numpy as np
from app import session as sess
from app.services import Ears,Profiles,decode,R,LOCAL

class DesktopTest(unittest.TestCase):
    def test_private_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Profiles(Path(tmp))
            test='placeholder_private_key_check_76'
            p.save('DeepSeek',dict(base_url='https://api.deepseek.com/v1',model='deepseek-flash',api_key=test),
                   voice=True,story=False,language='ja',volume=55)
            cfg=Profiles(Path(tmp))
            self.assertEqual(cfg.current()['api_key'],test)
            self.assertEqual(cfg.current()['language'],'ja')
            self.assertNotIn(test,p.file.read_text(encoding='utf8'))
            for name in [LOCAL,'Ollama','通义千问','自定义 · OpenAI 兼容']:
                self.assertEqual('',decode(name,cfg.cfg)['api_key'])
    def test_profile_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            saves=[root/'saved',root/'locallow']
            for s in saves:
                s.mkdir()
                (s/'system.sav').write_bytes(b'vanilla')
            with patch.multiple(sess,R=root,SAVES=saves,STATE=root/'pending.json',
                    prepare=lambda *a:None,check_idle=lambda:None),patch.object(sess.subprocess,'Popen') as game:
                game.return_value.pid=999
                a=sess.Session()
                a.launch()
                (saves[1]/'system.sav').write_bytes(b'mod')
                a.finish()
                self.assertEqual((saves[1]/'system.sav').read_bytes(),b'vanilla')
                b=sess.Session()
                b.launch()
                self.assertEqual((saves[1]/'system.sav').read_bytes(),b'mod')
                (saves[1]/'system.sav').write_bytes(b'mod2')
                b.lock.close()
                c=sess.Session() # auto-recover a previous interrupted run
                self.assertEqual((saves[1]/'system.sav').read_bytes(),b'vanilla')
                self.assertFalse(sess.STATE.exists())
                c.launch()
                self.assertEqual((saves[1]/'system.sav').read_bytes(),b'mod2')
                c.finish()
                (c.run/'after1/system.sav').write_bytes(b'bad')
                d=sess.Session()
                with self.assertRaises(RuntimeError):d.launch()
                d.finish()
                self.assertEqual((saves[1]/'system.sav').read_bytes(),b'vanilla')
                self.assertFalse(sess.STATE.exists())

    def test_offline_asr(self):
        ears=Ears()
        for lang,phrase in [('ja','グラス'),('zh','这一杯')]:
            f=R/f'voice/samples/fanxuner17-continuous/{lang}-1.wav'
            with wave.open(str(f),'rb') as w:
                y=np.frombuffer(w.readframes(w.getnframes()),'<i2').astype(np.float32)/32768
                got=ears.transcribe(y,w.getframerate())
                self.assertIn(phrase,got)
        self.assertEqual(ears.transcribe(np.zeros(16000,np.float32)),'')
if __name__=='__main__':unittest.main()
