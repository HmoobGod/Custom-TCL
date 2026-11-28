import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import tcl_remove as r

P,Q=r.RECOMMENDED[:2]
class Fake:
    def __init__(self):
        self.rows={P:[True,3],Q:[True,0]};self.serial='fixture';self.writes=[];self.version='1';self.flags='SYSTEM';self.private='';self.path='/product/app/Optional';self.shared=False;self.policy='Current Device Policy Manager state:';self.fail=None;self.j=None
    def identity(self):return {'serial':self.serial}
    def run(self,*a):
        if a[1:4]==('pm','list','packages'):
            return '\n'.join(f'package:{p} uid:{10001 if self.shared else 10001+i}' for i,p in enumerate(self.rows))
        if a[1:3]==('dumpsys','package'):
            p=a[-1];installed,state=self.rows[p];return f'Package [{p}] (x):\n pkgFlags=[{self.flags}]\n privateFlags=[{self.private}]\n versionCode={self.version}\n codePath={self.path}\n User 0: installed={str(installed).lower()} enabled={state}'
        if a[1]=='settings':return '1'
        if a[1:3]==('dumpsys','device_policy'):return self.policy
        if a[1:3]==('pm','uninstall'):
            assert self.j.exists();assert a[3:8]==('-k','--user','0','--versionCode',self.version);self.writes.append(a);self.rows[a[-1]]=[False,0]
            if self.fail==a[-1]:raise RuntimeError('disconnect after removal')
            return 'Success'
        if a[1:4]==('cmd','package','install-existing'):
            assert self.j.exists();assert a[4:6]==('--user','0');self.writes.append(a);self.rows[a[-1]]=[True,0];return 'Package installed for user: 0'
        if a[1:3] in (('pm','disable-user'),('pm','enable'),('pm','default-state')):
            assert self.j.exists();self.writes.append(a);self.rows[a[-1]][1]={'disable-user':3,'enable':1,'default-state':0}[a[2]];return ''
        raise AssertionError(a)
class Remove(unittest.TestCase):
    def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.j=Path(self.tmp.name)/'restore.json';self.a=Fake();self.a.j=self.j
    def tearDown(self):self.tmp.cleanup()
    def test_batch_and_restore_disabled(self):
        self.assertEqual(r.preview(self.a,[P,Q])['packages'][P]['original'],3);self.assertFalse(self.a.writes)
        r.apply(self.a,self.j,[P,Q]);self.assertFalse(any(x[0] for x in self.a.rows.values()));r.restore(self.a,self.j);self.assertEqual(self.a.rows,{P:[True,3],Q:[True,0]});self.assertFalse(self.j.exists())
    def test_partial(self):
        self.a.fail=P
        with self.assertRaises(RuntimeError):r.apply(self.a,self.j,[P,Q])
        self.a.fail=None;r.restore(self.a,self.j);self.assertEqual(self.a.rows,{P:[True,3],Q:[True,0]})
    def test_preexisting_removed(self):
        self.a.rows[P]=[False,0];r.apply(self.a,self.j,[P,Q]);r.restore(self.a,self.j);self.assertEqual(self.a.rows[P],[False,0]);self.assertEqual(self.a.rows[Q],[True,0])
    def test_noop(self):
        self.a.rows[P]=[False,0];self.assertFalse(r.apply(self.a,self.j,[P])['changed']);self.assertFalse(self.j.exists())
    def test_reject_protected_and_duplicates(self):
        for ps in (['com.google.android.gms'],['com.tcl.guard'],[P,P],[P+'; reboot'],list(r.REVIEW_ONLY),[r.ADVANCED[0]]):
            with self.assertRaises(ValueError):r.apply(self.a,self.j,ps)
        self.assertFalse(self.a.writes)
    def test_factory_and_policy(self):
        for key,value in [('flags','SYSTEM UPDATED_SYSTEM_APP'),('flags','HAS_CODE'),('private','PRIVILEGED'),('path','/data/app/X'),('shared',True),('policy','Permission Denial'),('policy','Device Policy Manager '+P)]:
            old=getattr(self.a,key);setattr(self.a,key,value)
            with self.assertRaises(RuntimeError):r.apply(self.a,self.j,[P,Q])
            setattr(self.a,key,old)
        self.assertFalse(self.a.writes);self.assertFalse(self.j.exists())
    def test_version_change(self):
        r.apply(self.a,self.j,[P]);self.a.version='2';n=len(self.a.writes)
        with self.assertRaises(RuntimeError):r.restore(self.a,self.j)
        self.assertEqual(len(self.a.writes),n)
    def test_wrong_device(self):
        r.apply(self.a,self.j,[P]);self.a.serial='other';n=len(self.a.writes)
        with self.assertRaises(RuntimeError):r.restore(self.a,self.j)
        self.assertEqual(len(self.a.writes),n)
    def test_tamper(self):
        r.apply(self.a,self.j,[P]);d=json.loads(self.j.read_text());d['packages']['com.google.android.gms']=d['packages'].pop(P);self.j.write_text(json.dumps(d));n=len(self.a.writes)
        with self.assertRaises(ValueError):r.restore(self.a,self.j)
        self.assertEqual(len(self.a.writes),n)
    def test_advanced_separate(self):
        p=r.ADVANCED[0];self.a.rows[p]=[True,0]
        with self.assertRaises(ValueError):r.apply(self.a,self.j,[P,p],True)
        with patch('tcl_remove.oem_preview',side_effect=RuntimeError('OEM dependencies uncertain')):
            with self.assertRaises(RuntimeError):r.apply(self.a,self.j,[p],True)
        self.assertFalse(self.a.writes)
    def test_conflicting_journal(self):
        folder=self.j.parent;(folder/'TCL-oem-restore.json').write_text('{}')
        with self.assertRaises(RuntimeError):r.operation(self.a,folder,'remove',[P])
        self.assertFalse(self.a.writes)
    def test_restore_state_conflict(self):
        r.apply(self.a,self.j,[P]);self.a.rows[P]=[True,1];n=len(self.a.writes)
        with self.assertRaises(RuntimeError):r.restore(self.a,self.j)
        self.assertEqual(len(self.a.writes),n)
