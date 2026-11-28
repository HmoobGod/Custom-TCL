import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import tcl_ota as m
from tcl_ui import ADB, FIRMWARE

NEW=FIRMWARE.replace('/8REI:', '/8REM:')  # synthetic; not verified hardware
PH='com.google.android.apps.photos'
PIN={'uid':10150,'version':'123','path':'/data/app/photos'}
class Fake:
    def __init__(self): self.dev={'serial':'fixture','model':'8188X','firmware':NEW}
    def identity(self): return dict(self.dev)

class OTA(unittest.TestCase):
    def test_read_only_rejects_mutation(self):
        a=object.__new__(m.ReadOnlyOTA)
        with patch.object(ADB,'run') as base:
            for args in [('shell','pm','disable-user','--user','0',PH),('shell','device_config','put','game_overlay',m.GAMES[0],'mode=2'),('shell','cmd','package','compile','-m','speed-profile',PH),('shell','settings','put','global','x','1'),('shell','reboot')]:
                with self.assertRaises(RuntimeError): a.run(*args)
            base.assert_not_called()
            a.run('shell','getprop','ro.build.fingerprint');base.assert_called_once()
    def test_candidate_identity_separate_from_production(self):
        a=object.__new__(m.ReadOnlyOTA);a.serial='fixture'
        values={'ro.product.model':'8188X','ro.build.version.release':'14','ro.build.fingerprint':NEW}
        def run(*args):return values[args[-1]] if args[1]=='getprop' else '0'
        with patch.object(a,'run',side_effect=run):
            self.assertEqual(a.identity()['firmware'],NEW)
            with self.assertRaises(RuntimeError): ADB.identity(a)
            values['ro.build.fingerprint']=NEW.replace('8REM','8XYZ')
            with self.assertRaises(RuntimeError):a.identity()
    def ledger(self,folder,serial='fixture'):
        j=Path(folder)/'TCL-oem-restore.json';j.write_text(json.dumps({'schema':'oem-1','device':{'serial':serial,'model':'8188X','firmware':FIRMWARE},'package':PH,'pin':PIN,'original':0}));return j
    def test_legacy_plan_retains_exact_bytes(self):
        with tempfile.TemporaryDirectory() as t:
            j=self.ledger(t);a=Fake();before=j.read_bytes()
            with patch.object(m,'optional_preview',return_value={'device':a.dev,'pin':PIN,'original':3}):
                result=m.journal_plan(a,t)
            self.assertTrue(result['eligible_for_review']);self.assertEqual(j.read_bytes(),before)
    def test_mismatch_never_migrates(self):
        with tempfile.TemporaryDirectory() as t:
            j=self.ledger(t);a=Fake();before=j.read_bytes()
            with patch.object(m,'optional_preview',return_value={'device':a.dev,'pin':{**PIN,'version':'124'},'original':3}):
                self.assertFalse(m.journal_plan(a,t)['eligible_for_review'])
            self.assertEqual(j.read_bytes(),before)
    def test_wrong_serial(self):
        with tempfile.TemporaryDirectory() as t:
            self.ledger(t,'different')
            with patch.object(m,'optional_preview') as p:
                with self.assertRaises(RuntimeError):m.journal_plan(Fake(),t)
                p.assert_not_called()
    def test_enabled_after_ota_is_not_owned_disabled(self):
        with tempfile.TemporaryDirectory() as t:
            self.ledger(t);a=Fake()
            with patch.object(m,'optional_preview',return_value={'device':a.dev,'pin':PIN,'original':0}):
                self.assertFalse(m.journal_plan(a,t)['eligible_for_review'])
    def test_journal_change_during_review(self):
        with tempfile.TemporaryDirectory() as t:
            j=self.ledger(t);a=Fake()
            def change(*args):
                j.write_text('{}');return {'device':a.dev,'pin':PIN,'original':3}
            with patch.object(m,'optional_preview',side_effect=change):
                with self.assertRaises(RuntimeError):m.journal_plan(a,t)
