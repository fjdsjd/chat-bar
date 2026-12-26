import json
import tempfile
import unittest
from pathlib import Path
from app.services import LOCAL,Profiles
from app.game import parse_options,options_text

class NativeOptions(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.profiles=Profiles(Path(tmp.name))
        self.raw='battle=2\nstory=1\nlanguage=1\nspeech=3\nsize=1\nvolume=3\npreset=2\nurl=https://local.invalid/v1\nmodel=one\nkey=not-a-real-key\nclear='
    def test_default_and_disabled(self):
        p=self.profiles
        self.assertTrue(p.cfg['battle'])
        self.assertEqual(p.cfg['size'],'V2 Pro')
        self.assertIn('size=1',options_text(p.cfg))
        self.assertEqual((p.cfg['language'],p.cfg['speech']),('zh','ja'))
        self.assertIn('battle=1',options_text(p.cfg))
        name,profile,o=parse_options(p.cfg,self.raw)
        self.assertEqual((name,o['battle'],o['story'],o['language'],o['speech'],o['volume']),
                         ('DeepSeek',False,True,'zh','ja',80))
        p.save(name,profile,**o)
        loaded=Profiles(p.file.parent)
        self.assertFalse(loaded.cfg['battle'])
        self.assertTrue(loaded.cfg['voice'])
        self.assertEqual(loaded.cfg['speech'],'ja')
    def test_credentials(self):
        p=self.profiles
        name,profile,o=parse_options(p.cfg,self.raw)
        p.save(name,profile,**o)
        self.assertNotIn('not-a-real-key',options_text(p.cfg))
        self.assertNotIn('not-a-real-key',p.file.read_text('utf8'))
        raw=self.raw.replace('not-a-real-key','')
        self.assertEqual('not-a-real-key',parse_options(p.cfg,raw)[1]['api_key'])
        self.assertFalse(parse_options(p.cfg,raw.replace('local.invalid','another.invalid'))[1]['api_key'])
        self.assertFalse(parse_options(p.cfg,raw.replace('\nkey=','\nkey=-'))[1]['api_key'])
        with self.assertRaises(ValueError):parse_options(p.cfg,self.raw.replace('https://','http://'))
    def test_existing_settings_keep_profile_when_splitting_languages(self):
        p=self.profiles
        name,profile,o=parse_options(p.cfg,self.raw)
        p.save(name,profile,**{**o,'language':'ja','volume':50})
        cfg=json.loads(p.file.read_text('utf8'))
        del cfg['speech']
        p.file.write_text(json.dumps(cfg),'utf8')
        saved=Profiles(p.file.parent)
        self.assertEqual((saved.cfg['language'],saved.cfg['speech']),('zh','ja'))
        self.assertEqual((saved.cfg['preset'],saved.cfg['volume'],saved.current()['api_key']),
                         (name,50,profile['api_key']))
        saved.save(name,profile,language='ja',speech='zh')
        reloaded=Profiles(p.file.parent)
        self.assertEqual((reloaded.cfg['language'],reloaded.cfg['speech']),('ja','zh'))
    def test_out_of_range_and_text_only(self):
        for k in ['language','battle','volume','preset','size']:
            import re
            with self.assertRaises(ValueError):parse_options(self.profiles.cfg,re.sub(k+'=\\d+',k+'=0',self.raw))
        o=parse_options(self.profiles.cfg,self.raw.replace('size=1','size=3'))[2]
        self.assertFalse(o['voice'])
        self.assertFalse(o['battle'])
        self.assertEqual(o['language'],'zh')
    def test_sovits_independent_of_text_and_voice_language(self):
        p=self.profiles
        for idx,model in enumerate(('V2 Pro','V5 Turbo'),1):
            n,profile,o=parse_options(p.cfg,self.raw.replace('size=1','size='+str(idx)))
            self.assertEqual((o['size'],o['voice'],o['language'],o['speech']),(model,True,'zh','ja'))
            p.save(n,profile,**o)
            loaded=Profiles(p.file.parent)
            self.assertEqual(loaded.cfg['size'],model)
            self.assertIn('size='+str(idx),options_text(loaded.cfg))
        disabled=parse_options(p.cfg,self.raw.replace('size=1','size=3'))[2]
        self.assertFalse(disabled['voice'])
        self.assertEqual(disabled['size'],'V5 Turbo')
        with self.assertRaises(ValueError):parse_options(p.cfg,self.raw.replace('size=1','size=4'))
    def test_retired_and_invalid_voice_sizes_upgrade_without_changing_other_settings(self):
        path=self.profiles.file
        for previous in ('0.6B','1.7B','V5 Dev','unknown',None,[],{},3,'v5turbo','V5 Turbo'):
            for enabled in (False,True):
                with self.subTest(previous=previous,enabled=enabled):
                    original=json.dumps(dict(size=previous,voice=enabled,preset=LOCAL,speech='zh',language='ja',volume=47))
                    path.write_text(original,'utf8')
                    p=Profiles(path.parent)
                    model='V5 Turbo' if previous in ('v5turbo','V5 Turbo') else 'V2 Pro'
                    self.assertEqual(path.read_text('utf8'),original)
                    self.assertEqual(p.cfg['size'],model)
                    self.assertEqual(p.cfg['voice'],enabled)
                    self.assertEqual(p.current()['model'],'Qwen3-4B-Instruct-2507')
                    self.assertEqual((p.cfg['speech'],p.cfg['language'],p.cfg['volume']),('zh','ja',47))
                    slot=3 if not enabled else (2 if model=='V5 Turbo' else 1)
                    self.assertIn('size='+str(slot),options_text(p.cfg))
                    p.save(LOCAL,p.current())
                    self.assertEqual(json.loads(path.read_text('utf8'))['size'],model)
