import json
import tempfile
import unittest
from pathlib import Path
from test_tcl_optional import PhotoFake, PHOTO
import tcl_background as b
import tcl_oem as o
import tcl_remove as r

DRIVE, MAPS = b.TARGETS

class Fake(PhotoFake):
    def __init__(self, p=DRIVE):
        super().__init__(); self.p=p; self.mode='allow'; self.raw=None; self.ops=[]; self.failop=False; self.dev={'serial':'fixture'}
    def identity(self):return self.dev.copy()
    def run(self,*a):
        if a[1:3]==('cmd','appops'):
            if a[3]=='get': return self.raw if self.raw is not None else 'RUN_ANY_IN_BACKGROUND: '+self.mode
            assert self.j.exists(); self.ops.append(a);self.mode=a[-1]
            if self.failop:raise RuntimeError('disconnect')
            return ''
        return super().run(*a).replace(PHOTO,self.p)

class Background(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.j=Path(self.tmp.name)/'TCL-background-restore.json'; self.a=Fake();self.a.j=self.j
    def tearDown(self): self.tmp.cleanup()
    def test_apply_restore(self):
        b.apply(self.a,self.j,DRIVE);self.assertEqual(self.a.mode,'ignore'); self.assertEqual(self.a.state,0);b.restore(self.a,self.j);self.assertEqual(self.a.mode,'allow');self.assertFalse(self.j.exists());self.assertFalse(self.a.writes)
    def test_default_mode(self):
        self.a.raw='No operations.\nDefault mode: allow'; self.assertEqual(b.preview(self.a,DRIVE)['mode'],'allow')
    def test_reject_modes(self):
        for raw in ['No operations.', 'Uid mode: RUN_ANY_IN_BACKGROUND: allow\nRUN_ANY_IN_BACKGROUND: allow','RUN_ANY_IN_BACKGROUND: deny','RUN_ANY_IN_BACKGROUND: allow\nRUN_ANY_IN_BACKGROUND: ignore','RUN_ANY_IN_BACKGROUND: allow; garbage=1']:
            self.a.raw=raw
            with self.assertRaises(RuntimeError):b.apply(self.a,self.j,DRIVE)
        self.assertFalse(self.a.ops)
    def test_preexisting_ignore(self):
        self.a.mode='ignore';self.assertFalse(b.apply(self.a,self.j,DRIVE)['changed']);self.assertFalse(self.j.exists())
    def test_disabled_rejected(self):
        self.a.state=3
        with self.assertRaises(RuntimeError):b.apply(self.a,self.j,DRIVE)
        self.assertFalse(self.a.ops)
    def test_protected_rejected(self):
        for p in (PHOTO,'com.google.android.gms','com.openai.chatgpt','com.google.android.youtube'):
            with self.assertRaises(ValueError):b.apply(self.a,self.j,p)
        self.assertFalse(self.a.ops)
    def test_partial_recovery(self):
        self.a.failop=True
        with self.assertRaises(RuntimeError):b.apply(self.a,self.j,DRIVE)
        self.a.failop=False;b.restore(self.a,self.j);self.assertEqual(self.a.mode,'allow')
    def test_pin_change(self):
        b.apply(self.a,self.j,DRIVE);self.a.version=2
        with self.assertRaises(RuntimeError):b.restore(self.a,self.j)
        self.assertEqual(len(self.a.ops),1)
    def test_uid_override_restore(self):
        b.apply(self.a,self.j,DRIVE);self.a.raw='Uid mode: RUN_ANY_IN_BACKGROUND: ignore'
        with self.assertRaises(RuntimeError):b.restore(self.a,self.j)
        self.assertEqual(len(self.a.ops),1)
    def test_photos_ledger_unchanged(self):
        prior=self.j.with_name('TCL-oem-restore.json');prior.write_text(json.dumps({'schema':'oem-1','device':self.a.identity(),'package':PHOTO,'pin':{'uid':10123,'version':'1','path':'/data/app/Photos'},'original':0}));before=prior.read_bytes()
        b.apply(self.a,self.j,DRIVE);b.restore(self.a,self.j);self.assertEqual(prior.read_bytes(),before)
    def test_overlap_ledger(self):
        prior=self.j.with_name('TCL-oem-restore.json');prior.write_text(json.dumps({'schema':'oem-1','device':self.a.identity(),'package':DRIVE,'pin':{'uid':10123,'version':'1','path':'/data/app/Drive'},'original':0}))
        with self.assertRaises(RuntimeError):b.apply(self.a,self.j,DRIVE)
        self.assertFalse(self.a.ops)
    def test_maps_updated_disable_not_remove(self):
        self.a.p=MAPS;self.assertEqual(o.preview(self.a,MAPS)['original'],0)
        with self.assertRaisesRegex(RuntimeError,'Updated system app'):r.inspect(self.a,MAPS)
        o.apply(self.a,self.j,MAPS);self.assertEqual(self.a.state,3)
    def test_maps_critical_hidden_refused(self):
        self.a.p=MAPS;self.a.bad_hidden=True
        with self.assertRaises(RuntimeError):b.apply(self.a,self.j,MAPS)
        self.assertFalse(self.a.ops)
