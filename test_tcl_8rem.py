import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import tcl_8rem as m
from tcl_ui import ADB, FIRMWARE

PH='com.google.android.apps.photos'
PIN={'uid':10150,'version':'123','path':'/data/app/fixture'}
DEV={'serial':'fixture','model':'8188X','firmware':m.EXACT_8REM}

class Test8REM(unittest.TestCase):
    def adapter(self, cls=m.ScopedOTA):
        a=object.__new__(cls); a.serial='fixture';return a
    def test_exact_gate(self):
        a=self.adapter(); vals={**m.EXPECTED,'ro.product.model':'8188X','ro.build.version.release':'14','ro.build.fingerprint':m.EXACT_8REM}
        with patch.object(ADB,'run',side_effect=lambda *args: vals[args[-1]] if args[1]=='getprop' else '0'):
            self.assertEqual(a.identity(),DEV)
            vals['ro.boot.flash.locked']='0'
            with self.assertRaises(RuntimeError):a.identity()
            vals['ro.boot.flash.locked']='1';vals['ro.build.fingerprint']=m.EXACT_8REM.replace('UP1A','OTHER')
            with self.assertRaises(RuntimeError):a.identity()
    def test_scoped_commands(self):
        a=self.adapter()
        with patch.object(a,'identity',return_value=DEV),patch.object(ADB,'run') as run:
            for cmd in [('shell','cmd','game','mode','--user','0','performance','com.retroarch'),('shell','pm','disable-user','--user','0','com.google.android.youtube'),('shell','cmd','package','compile','-m','speed','com.openai.chatgpt'),('shell','settings','put','global','foo','0'),('shell','service','call','tct-firefly-power','1')]:
                with self.assertRaises(RuntimeError):a.run(*cmd)
            run.assert_not_called()
            a.run('shell','pm','disable-user','--user','0',PH)
            a.run('shell','settings','put','global','animator_duration_scale','0.5')
            a.run('shell','cmd','appops','set','--user','0','com.google.android.apps.docs',m.OP,'ignore')
            self.assertEqual(run.call_count,3)
    def test_manufacturer_stays_blocked_on_new(self):
        a=self.adapter()
        with patch.object(a,'identity',return_value=DEV),patch.object(ADB,'run') as run:
            with self.assertRaises(RuntimeError):a.run('shell','pm','disable-user','--user','0','com.tct.retaildemo')
            run.assert_not_called()
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.folder=Path(self.tmp.name);self.j=self.folder/'TCL-oem-restore.json'
        self.data={'schema':'oem-1','device':{**DEV,'firmware':FIRMWARE},'package':PH,'pin':PIN,'original':0}
        self.j.write_text(json.dumps(self.data));self.old=self.j.read_bytes()
        self.a=self.adapter(m.ExactReadOnly)
    def plan(self):
        import hashlib
        return {'eligible_for_review':True,'old_ledger_sha256':hashlib.sha256(self.old).hexdigest(),'active_journals':[self.j.name]}
    def test_migrate_byte_backup(self):
        with patch.object(self.a,'identity',return_value=DEV),patch.object(m,'journal_plan',return_value=self.plan()) as plan,patch.object(ADB,'run') as run:
            result=m.migrate_optional(self.a,self.folder)
            self.assertTrue(result['migrated']);self.assertEqual(plan.call_count,2);run.assert_not_called()
        self.assertEqual((self.folder/result['backup']).read_bytes(),self.old)
        self.assertEqual(json.loads(self.j.read_bytes()),{**self.data,'device':DEV})
    def test_preflight_failure(self):
        with patch.object(self.a,'identity',return_value=DEV),patch.object(m,'journal_plan',return_value={**self.plan(),'eligible_for_review':False}):
            with self.assertRaises(RuntimeError):m.migrate_optional(self.a,self.folder)
        self.assertEqual(self.j.read_bytes(),self.old);self.assertFalse(list(self.folder.glob('*.bak')))
    def test_second_preflight_failure_retains_backup(self):
        with patch.object(self.a,'identity',return_value=DEV),patch.object(m,'journal_plan',side_effect=[self.plan(),{}]):
            with self.assertRaises(RuntimeError):m.migrate_optional(self.a,self.folder)
        self.assertEqual(self.j.read_bytes(),self.old);self.assertEqual(next(self.folder.glob('*.bak')).read_bytes(),self.old)
    def test_replace_failure_retains_backup(self):
        with patch.object(self.a,'identity',return_value=DEV),patch.object(m,'journal_plan',return_value=self.plan()),patch.object(m,'replace_ledger',side_effect=OSError('failure')):
            with self.assertRaises(OSError):m.migrate_optional(self.a,self.folder)
        self.assertEqual(self.j.read_bytes(),self.old);self.assertEqual(next(self.folder.glob('*.bak')).read_bytes(),self.old)
    def test_other_journal_blocks(self):
        with patch.object(self.a,'identity',return_value=DEV),patch.object(m,'journal_plan',return_value={**self.plan(),'active_journals':[self.j.name,'TCL-ui-restore.json']}):
            with self.assertRaises(RuntimeError):m.migrate_optional(self.a,self.folder)
        self.assertEqual(self.j.read_bytes(),self.old)
    def test_repeat_is_noop(self):
        self.j.write_text(json.dumps({**self.data,'device':DEV})); before=self.j.read_bytes()
        with patch.object(self.a,'identity',return_value=DEV),patch.object(m,'preview',return_value={'device':DEV,'pin':PIN,'original':3}),patch.object(m,'replace_ledger') as replace:
            self.assertTrue(m.migrate_optional(self.a,self.folder)['already_current']);replace.assert_not_called()
        self.assertEqual(before,self.j.read_bytes())
