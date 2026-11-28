import tempfile, unittest, json
from pathlib import Path
import tcl_oem as o
P='com.tct.retaildemo'
class Fake:
    def __init__(self):self.state=0;self.writes=[];self.fail=False;self.uid=10123;self.flags='SYSTEM';self.private='';self.version=1;self.shared=False;self.demo='0';self.services=False;self.j=None
    def identity(self):return {'serial':'fixture'}
    def run(self,*a):
        if a[1:4]==('pm','list','packages'):return f'package:{P} uid:{self.uid}\npackage:com.example.other uid:{self.uid if self.shared else 10124}'
        if a[1:3]==('dumpsys','package'):return f'Package [{P}] (a):\n pkgFlags=[{self.flags}]\n privateFlags=[{self.private}]\n versionCode={self.version} minSdk=23\n codePath=/system/app/Demo\n User 0: installed=true enabled={self.state}'
        if a[1]=='settings':return self.demo if a[-1]=='device_demo_mode' else '1'
        if a[1:4]==('dumpsys','activity','services'):return 'ACTIVITY MANAGER SERVICES (dumpsys activity services)\n'+('ServiceRecord' if self.services else '(nothing)')
        if a[1:3]==('dumpsys','device_policy'):return 'Current Device Policy Manager state:'
        if a[1]=='pm':
            assert self.j.exists();self.writes.append(a);self.state={'default-state':0,'enable':1,'disable-user':3}[a[2]]
            if self.fail:raise RuntimeError('disconnect after mutation')
            return ''
        raise AssertionError(a)
class OEM(unittest.TestCase):
    def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.j=Path(self.tmp.name)/'journal.json';self.a=Fake();self.a.j=self.j
    def tearDown(self):self.tmp.cleanup()
    def test_apply_restore(self):
        self.assertEqual(o.preview(self.a,P)['original'],0);self.assertFalse(self.a.writes);o.apply(self.a,self.j,P);self.assertEqual(self.a.state,3);o.restore(self.a,self.j);self.assertEqual(self.a.state,0)
    def test_partial(self):
        self.a.fail=True
        with self.assertRaises(RuntimeError):o.apply(self.a,self.j,P)
        self.a.fail=False;o.restore(self.a,self.j);self.assertEqual(self.a.state,0)
    def test_protected(self):
        for p in ('com.tcl.guard','com.google.android.gms','com.tct.reducesar',P+'; reboot'):
            with self.assertRaises(ValueError):o.apply(self.a,self.j,p)
        self.assertFalse(self.a.writes)
    def test_gates(self):
        for attr,val in [('uid',1000),('shared',True),('private','PRIVILEGED'),('flags','PERSISTENT'),('demo','1'),('services',True)]:
            old=getattr(self.a,attr);setattr(self.a,attr,val)
            with self.assertRaises(RuntimeError):o.apply(self.a,self.j,P)
            setattr(self.a,attr,old)
        self.assertFalse(self.a.writes);self.assertFalse(self.j.exists())
    def test_restore_version(self):
        o.apply(self.a,self.j,P);self.a.version=2;n=len(self.a.writes)
        with self.assertRaises(RuntimeError):o.restore(self.a,self.j)
        self.assertEqual(len(self.a.writes),n)
    def test_restore_service(self):
        o.apply(self.a,self.j,P);self.a.services=True;o.restore(self.a,self.j);self.assertEqual(self.a.state,0)
    def test_already_disabled(self):
        self.a.state=3;self.assertFalse(o.apply(self.a,self.j,P)['changed']);self.assertFalse(self.j.exists())
    def test_tamper(self):
        o.apply(self.a,self.j,P);d=json.loads(self.j.read_text());d['package']='com.tcl.guard';self.j.write_text(json.dumps(d));n=len(self.a.writes)
        with self.assertRaises(ValueError):o.restore(self.a,self.j)
        self.assertEqual(len(self.a.writes),n)
