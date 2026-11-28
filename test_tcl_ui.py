import json, tempfile, unittest
from pathlib import Path
from tcl_ui import *

class Fake:
    def __init__(self): self.values=dict.fromkeys(KEYS,'1.0'); self.writes=[]; self.fail=None; self.serial='fake'; self.wrong=False
    def identity(self):
        if self.wrong: raise RuntimeError('wrong device')
        return {'serial':self.serial,'firmware':FIRMWARE,'model':MODEL}
    def get(self,k):
        v=self.values[k]
        if not valid(v): raise RuntimeError('unknown value')
        return v
    def put(self,k,v):
        self.writes.append((k,v)); self.values[k]=v
        if k==self.fail: raise RuntimeError('injected failure after write')

class Test(unittest.TestCase):
    def setUp(self): self.tmp=tempfile.TemporaryDirectory(); self.j=Path(self.tmp.name)/'journal.json'; self.a=Fake()
    def tearDown(self): self.tmp.cleanup()
    def test_preview(self): self.assertEqual(preview(self.a),self.a.values); self.assertFalse(self.a.writes)
    def test_apply_restore(self):
        original=self.a.values.copy(); apply(self.a,self.j); self.assertEqual(set(self.a.values.values()),{TARGET}); restore(self.a,self.j); self.assertEqual(self.a.values,original); self.assertFalse(self.j.exists())
    def test_preserve_fast(self):
        self.a.values[KEYS[0]]='0'; self.a.values[KEYS[1]]='0.5'; apply(self.a,self.j); self.assertEqual(self.a.writes,[(KEYS[2],TARGET)])
    def test_absent(self):
        self.a.values[KEYS[1]]='null'; self.assertRaises(RuntimeError,apply,self.a,self.j); self.assertFalse(self.a.writes)
    def test_wrong_device(self):
        self.a.wrong=True; self.assertRaises(RuntimeError,apply,self.a,self.j); self.assertFalse(self.j.exists())
    def test_existing(self):
        apply(self.a,self.j); old=self.j.read_bytes(); self.assertRaises(RuntimeError,apply,self.a,self.j); self.assertEqual(self.j.read_bytes(),old)
    def test_failure_recover(self):
        self.a.fail=KEYS[1]; self.assertRaises(RuntimeError,apply,self.a,self.j); self.assertTrue(self.j.exists()); self.a.fail=None; restore(self.a,self.j); self.assertEqual(set(self.a.values.values()),{'1.0'})
    def test_external_edit(self):
        apply(self.a,self.j); self.a.values[KEYS[1]]='2'; n=len(self.a.writes); self.assertRaises(RuntimeError,restore,self.a,self.j); self.assertEqual(len(self.a.writes),n)
    def test_wrong_serial(self):
        apply(self.a,self.j); self.a.serial='different'; self.assertRaises(RuntimeError,restore,self.a,self.j)
    def test_bad_journal(self):
        apply(self.a,self.j); d=json.loads(self.j.read_text()); d['original']['adb_enabled']='1'; self.j.write_text(json.dumps(d)); self.assertRaises(RuntimeError,restore,self.a,self.j)
    def test_lock(self):
        with lock(self.j): self.assertRaises(FileExistsError,apply,self.a,self.j)
    def test_noop(self):
        self.a.values=dict.fromkeys(KEYS,'0.5'); self.assertEqual(apply(self.a,self.j),{}); self.assertFalse(self.j.exists())
    def test_numeric_validation(self):
        for s in ['nan','null','1; id','-1','1e3','']:
            self.assertFalse(valid(s))

if __name__=='__main__': unittest.main()
