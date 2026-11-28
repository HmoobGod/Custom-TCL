import json
import tempfile
import unittest
from pathlib import Path
import tcl_optimize as o
from tcl_ui import KEYS
from tcl_system import APPROVED

class Fake:
    def __init__(self):
        self.serial='fixture'; self.states=dict.fromkeys(APPROVED,3);self.values=dict.fromkeys(KEYS,'1.0');self.writes=[];self.mode='allow';self.uid=10123;self.shared=False;self.privileged=False;self.services=False;self.fail=None;self.opraw=None;self.j=None
    def identity(self):return {'serial':self.serial}
    def get(self,k):return self.values[k]
    def put(self,k,v):
        assert self.j.exists();self.writes.append((k,v));self.values[k]=v
        if self.fail==k:raise RuntimeError('failure after write')
    def run(self,*a):
        if a[1:4]==('pm','list','packages'):return f'package:{o.NPS} uid:{self.uid}\npackage:com.example.app uid:{self.uid if self.shared else 10124}'
        if a[1:3]==('dumpsys','package'):
            p=a[-1];return f'Package [{p}] (a):\n    flags=[{"PRIVILEGED" if self.privileged else "SYSTEM"}]\n    User 0: installed=true enabled={0 if p==o.NPS else self.states[p]}'
        if a[1:4]==('dumpsys','activity','services'):return 'ACTIVITY MANAGER SERVICES (dumpsys activity services)\n  '+('ServiceRecord' if self.services else '(nothing)')
        if a[1:4]==('cmd','appops','get'):return self.opraw if self.opraw is not None else f'{o.OP}: {self.mode}'
        if a[1:4]==('cmd','appops','set'):
            assert self.j.exists();self.writes.append(a);self.mode=a[-1]
            if self.fail=='nps':raise RuntimeError('failure after write')
            return ''
        if a[1]=='pm':
            assert self.j.exists();self.writes.append(a);self.states[a[-1]]={'disable-user':3,'default-state':0,'enable':1}[a[2]]
            if self.fail==a[-1]:raise RuntimeError('failure after write')
            return ''
        raise AssertionError(a)

class Optimize(unittest.TestCase):
    def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.j=Path(self.tmp.name)/'restore.json';self.a=Fake();self.a.j=self.j
    def tearDown(self):self.tmp.cleanup()
    def test_quick_preserve_prior_disabled(self):
        p=sorted(APPROVED)[0];self.a.states[p]=0;self.a.values[KEYS[0]]='0';before=self.a.states.copy();ui=self.a.values.copy()
        self.assertEqual(o.quick_preview(self.a)['packages'],{p:0});self.assertFalse(self.a.writes)
        o.apply_quick(self.a,self.j);self.assertEqual(set(self.a.states.values()),{3});o.restore_quick(self.a,self.j);self.assertEqual(self.a.states,before);self.assertEqual(self.a.values,ui)
    def test_repeat(self):
        for _ in range(2):o.apply_quick(self.a,self.j);o.restore_quick(self.a,self.j)
        self.assertEqual(len(list(self.j.parent.glob('*.restored.*'))),2)
    def test_noop(self):self.a.values=dict.fromkeys(KEYS,'0.5');self.assertFalse(o.apply_quick(self.a,self.j)['changed']);self.assertFalse(self.j.exists())
    def test_partial(self):
        self.a.fail=KEYS[0]
        with self.assertRaises(RuntimeError):o.apply_quick(self.a,self.j)
        self.a.fail=None;o.restore_quick(self.a,self.j);self.assertEqual(set(self.a.values.values()),{'1.0'})
    def test_conflict(self):
        o.apply_quick(self.a,self.j);self.a.values[KEYS[0]]='2';n=len(self.a.writes)
        with self.assertRaises(RuntimeError):o.restore_quick(self.a,self.j)
        self.assertEqual(len(self.a.writes),n)
    def test_tampered(self):
        o.apply_quick(self.a,self.j);d=json.loads(self.j.read_text());d['packages']['com.google.android.gms']=0;self.j.write_text(json.dumps(d));n=len(self.a.writes)
        with self.assertRaises(RuntimeError):o.restore_quick(self.a,self.j)
        self.assertEqual(len(self.a.writes),n)
    def test_wrong_serial(self):
        o.apply_quick(self.a,self.j);self.a.serial='other';n=len(self.a.writes)
        with self.assertRaises(RuntimeError):o.restore_quick(self.a,self.j)
        self.assertEqual(len(self.a.writes),n)
    def test_nps_apply_restore(self):
        self.assertEqual(o.nps_probe(self.a)['mode'],'allow');self.assertFalse(self.a.writes);o.apply_nps(self.a,self.j);self.assertEqual(self.a.mode,'ignore');o.restore_nps(self.a,self.j);self.assertEqual(self.a.mode,'allow')
    def test_nps_noop(self):self.a.mode='ignore';self.assertFalse(o.apply_nps(self.a,self.j)['changed']);self.assertFalse(self.j.exists())
    def test_nps_ineligible(self):
        for k,v in [('shared',True),('privileged',True),('services',True),('uid',1000),('opraw','No operations.'),('opraw','Uid mode: RUN_ANY_IN_BACKGROUND: allow\nRUN_ANY_IN_BACKGROUND: allow')]:
            old=getattr(self.a,k);setattr(self.a,k,v)
            with self.assertRaises(RuntimeError):o.apply_nps(self.a,self.j)
            setattr(self.a,k,old)
        self.assertFalse(self.a.writes);self.assertFalse(self.j.exists())
    def test_nps_partial(self):
        self.a.fail='nps'
        with self.assertRaises(RuntimeError):o.apply_nps(self.a,self.j)
        self.a.fail=None;o.restore_nps(self.a,self.j);self.assertEqual(self.a.mode,'allow')
    def test_nps_uid_changed(self):
        o.apply_nps(self.a,self.j);self.a.uid+=5;n=len(self.a.writes)
        with self.assertRaises(RuntimeError):o.restore_nps(self.a,self.j)
        self.assertEqual(len(self.a.writes),n)
    def test_nps_restore_active_service(self):
        o.apply_nps(self.a,self.j);self.a.services=True;o.restore_nps(self.a,self.j);self.assertEqual(self.a.mode,'allow')
