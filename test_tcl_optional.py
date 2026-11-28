import tempfile, unittest
from pathlib import Path
from test_tcl_oem import Fake, P
import tcl_oem as o
import tcl_remove as r
PHOTO='com.google.android.apps.photos'
class PhotoFake(Fake):
    def __init__(self):
        super().__init__();self.updated=True;self.hidden=False;self.bad_hidden=False
    def run(self,*a):
        if a[1:3]==('dumpsys','package'):
            raw=super().run(*a).replace(P,PHOTO).replace('installed=true','installed=true hidden='+str(self.hidden).lower()+' suspended=false')
            if self.updated:
                raw=raw.replace('pkgFlags=[SYSTEM]','pkgFlags=[SYSTEM UPDATED_SYSTEM_APP]').replace('/system/app/Demo','/data/app/~~abc/Photos-xyz')
                raw+='\nHidden system packages:\n Package ['+PHOTO+'] (b):\n pkgFlags=[SYSTEM]\n privateFlags=['+('PRIVILEGED' if self.bad_hidden else 'PRODUCT')+']\n versionCode=1 minSdk=23\n codePath=/product/app/Photos\n User 0: installed=true enabled=0'
            return raw
        return super().run(*a).replace(P,PHOTO) if a[1:4]==('pm','list','packages') else super().run(*a)
class OptionalTrial(unittest.TestCase):
    def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.j=Path(self.tmp.name)/'journal.json';self.a=PhotoFake();self.a.j=self.j
    def tearDown(self):self.tmp.cleanup()
    def test_disable_restore_updated(self):
        self.assertEqual(o.preview(self.a,PHOTO)['pin']['path'],'/data/app/~~abc/Photos-xyz');o.apply(self.a,self.j,PHOTO);self.assertEqual(self.a.state,3);o.restore(self.a,self.j);self.assertEqual(self.a.state,0)
    def test_not_in_remove(self):
        self.assertNotIn(PHOTO,r.ALLOWED)
        with self.assertRaises(ValueError):r.select([PHOTO],True)
    def test_critical_hidden_record_refused(self):
        self.a.bad_hidden=True
        with self.assertRaises(RuntimeError):o.apply(self.a,self.j,PHOTO)
        self.assertFalse(self.a.writes)
    def test_hidden_refused(self):
        self.a.hidden=True
        with self.assertRaises(RuntimeError):o.apply(self.a,self.j,PHOTO)
        self.assertFalse(self.a.writes)
    def test_version_changed_restore_refused(self):
        o.apply(self.a,self.j,PHOTO);self.a.version=2;n=len(self.a.writes)
        with self.assertRaises(RuntimeError):o.restore(self.a,self.j)
        self.assertEqual(len(self.a.writes),n)
    def test_factory_restore(self):
        self.a.updated=False;o.apply(self.a,self.j,PHOTO);o.restore(self.a,self.j);self.assertEqual(self.a.state,0)
