import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import tcl_remove as r
from test_tcl_remove import Fake, P, Q

class Ledger(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.j=Path(self.tmp.name)/'restore.json';self.a=Fake();self.a.j=self.j
    def tearDown(self):self.tmp.cleanup()
    def test_append_and_restore(self):
        r.apply(self.a,self.j,[P]);r.apply(self.a,self.j,[Q]);d=json.loads(self.j.read_text());self.assertEqual(d['schema'],'remove-2');self.assertEqual(d['packages'][P]['original'],3);self.assertEqual(set(d['packages']),{P,Q});r.restore(self.a,self.j);self.assertEqual(self.a.rows,{P:[True,3],Q:[True,0]})
    def test_prior_partial_blocks_extension(self):
        r.apply(self.a,self.j,[P]);self.a.rows[P]=[True,0];n=len(self.a.writes)
        with self.assertRaises(RuntimeError):r.apply(self.a,self.j,[Q])
        self.assertEqual(len(self.a.writes),n)
    def test_append_interrupted_journal(self):
        r.apply(self.a,self.j,[P]);before=self.j.read_bytes();n=len(self.a.writes)
        with patch('tcl_remove.os.replace',side_effect=OSError('failure')):
            with self.assertRaises(OSError):r.apply(self.a,self.j,[Q])
        self.assertEqual(self.j.read_bytes(),before);self.assertEqual(len(self.a.writes),n)
    def test_append_partial_write_restore(self):
        r.apply(self.a,self.j,[P]);self.a.fail=Q
        with self.assertRaises(RuntimeError):r.apply(self.a,self.j,[Q])
        self.a.fail=None;r.restore(self.a,self.j);self.assertEqual(self.a.rows,{P:[True,3],Q:[True,0]})
    def test_advanced_append(self):
        r.apply(self.a,self.j,[P]);p='com.tct.smart.switchphone';self.a.rows[p]=[True,0]
        pin,_,state=r.inspect(self.a,p)
        with patch('tcl_remove.oem_preview',return_value={'pin':pin,'original':state,'device':self.a.identity()}):
            r.apply(self.a,self.j,[p],True)
        r.restore(self.a,self.j);self.assertEqual(self.a.rows[p],[True,0]);self.assertEqual(self.a.rows[P],[True,3])
    def test_repeat_noop(self):
        r.apply(self.a,self.j,[P]);before=self.j.read_bytes();self.assertFalse(r.apply(self.a,self.j,[P])['changed']);self.assertEqual(before,self.j.read_bytes())
    def test_optional_not_recommended(self):
        for p in ('com.google.android.apps.maps','com.tct.smart.switchphone'):
            self.assertIn(p,r.ADVANCED);self.assertNotIn(p,r.RECOMMENDED)
            with self.assertRaises(ValueError):r.select([p])
    def test_wrong_action(self):
        with self.assertRaises(ValueError):r.operation(self.a,self.j.parent,'bogus',[P])
        self.assertFalse(self.a.writes)
