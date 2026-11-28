import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import tcl_ui as u
from test_tcl_ui import Fake

class InstantProfile(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.j=Path(self.tmp.name)/'restore.json'; self.a=Fake()
    def tearDown(self): self.tmp.cleanup()
    def test_instant_preserves_existing_zero_and_restores_mixed(self):
        self.a.values=dict(zip(u.KEYS,('0','0.5','1.0'))); original=self.a.values.copy()
        self.assertEqual(set(u.apply(self.a,self.j,'0')),set(u.KEYS[1:]))
        self.assertEqual(set(self.a.values.values()),{'0'})
        self.assertEqual(json.loads(self.j.read_text())['schema'],2)
        u.restore(self.a,self.j); self.assertEqual(self.a.values,original)
    def test_partial_failure_recovery(self):
        self.a.fail=u.KEYS[1]
        with self.assertRaises(RuntimeError): u.apply(self.a,self.j,'0')
        self.a.fail=None; u.restore(self.a,self.j); self.assertEqual(set(self.a.values.values()),{'1.0'})
    def test_external_change_no_restore_writes(self):
        u.apply(self.a,self.j,'0'); self.a.values[u.KEYS[1]]='0.5'; n=len(self.a.writes)
        with self.assertRaises(RuntimeError): u.restore(self.a,self.j)
        self.assertEqual(len(self.a.writes),n); self.assertTrue(self.j.exists())
    def test_target_tamper(self):
        u.apply(self.a,self.j,'0'); data=json.loads(self.j.read_text()); data['schema']=1; self.j.write_text(json.dumps(data)); n=len(self.a.writes)
        with self.assertRaises(RuntimeError): u.restore(self.a,self.j)
        self.assertEqual(len(self.a.writes),n)
    def test_invalid_target(self):
        with self.assertRaises(ValueError): u.apply(self.a,self.j,'2')
        self.assertFalse(self.a.writes); self.assertFalse(self.j.exists())
    def test_readback_failure_retains_journal(self):
        with patch.object(self.a,'put',return_value=None):
            with self.assertRaises(RuntimeError): u.apply(self.a,self.j,'0')
        self.assertTrue(self.j.exists()); u.restore(self.a,self.j)
    def test_noop(self):
        self.a.values=dict.fromkeys(u.KEYS,'0.0')
        self.assertEqual(u.apply(self.a,self.j,'0'),{}); self.assertFalse(self.j.exists())
