import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import tcl_oem as o
import tcl_remove as removal
from test_tcl_optional import PhotoFake, PHOTO

DRIVE='com.google.android.apps.docs'
class MultiFake:
    def __init__(self,j):
        self.apps={PHOTO:PhotoFake(),DRIVE:PhotoFake()}
        self.apps[DRIVE].uid=10126
        self.j=j;self.writes=[];self.dev={'serial':'fixture'}
        for app in self.apps.values(): app.j=j
    def identity(self):return self.dev.copy()
    def run(self,*a):
        if a[1:4]==('pm','list','packages'):
            return '\n'.join(f'package:{p} uid:{v.uid}' for p,v in self.apps.items())
        if a[1:3]==('dumpsys','package'):
            p=a[-1];return self.apps[p].run(*a).replace(PHOTO,p)
        if a[1]=='pm':
            self.writes.append(a);return self.apps[a[-1]].run(*a)
        return self.apps[PHOTO].run(*a)

class Ledger(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.j=Path(self.tmp.name)/'ledger.json';self.a=MultiFake(self.j)
    def tearDown(self):self.tmp.cleanup()
    def apply_both(self):
        o.apply(self.a,self.j,PHOTO);legacy=json.loads(self.j.read_text());self.assertEqual(legacy['schema'],'oem-1')
        self.assertEqual(o.apply(self.a,self.j,DRIVE)['total_recorded'],2)
        d=json.loads(self.j.read_text());self.assertEqual(d['schema'],'oem-2');self.assertEqual(d['packages'][PHOTO],{'pin':legacy['pin'],'original':legacy['original']})
        self.assertEqual([a.state for a in self.a.apps.values()],[3,3])
    def test_migrate_and_restore_selected(self):
        self.apply_both();r=o.restore(self.a,self.j,DRIVE);self.assertEqual(r['remaining'],1);self.assertTrue(Path(r['archive']).exists())
        self.assertEqual(self.a.apps[PHOTO].state,3);self.assertEqual(self.a.apps[DRIVE].state,0)
        self.assertEqual(list(json.loads(self.j.read_text())['packages']),[PHOTO]);o.restore(self.a,self.j,PHOTO);self.assertFalse(self.j.exists())
    def test_restore_all(self):
        self.apply_both();o.restore(self.a,self.j);self.assertEqual([a.state for a in self.a.apps.values()],[0,0]);self.assertFalse(self.j.exists())
    def test_legacy_noop_unchanged(self):
        o.apply(self.a,self.j,PHOTO);before=self.j.read_bytes();n=len(self.a.writes)
        self.assertFalse(o.apply(self.a,self.j,PHOTO)['changed']);self.assertEqual(self.j.read_bytes(),before);self.assertEqual(len(self.a.writes),n)
    def test_preexisting_disabled_not_owned(self):
        o.apply(self.a,self.j,PHOTO);self.a.apps[DRIVE].state=3;before=self.j.read_bytes();self.assertFalse(o.apply(self.a,self.j,DRIVE)['changed']);self.assertEqual(self.j.read_bytes(),before)
    def test_old_pin_change_blocks_extension(self):
        o.apply(self.a,self.j,PHOTO);before=self.j.read_bytes();self.a.apps[PHOTO].version=2;n=len(self.a.writes)
        with self.assertRaises(RuntimeError):o.apply(self.a,self.j,DRIVE)
        self.assertEqual(self.j.read_bytes(),before);self.assertEqual(len(self.a.writes),n)
    def test_partial_extension_recovery(self):
        o.apply(self.a,self.j,PHOTO);self.a.apps[DRIVE].fail=True
        with self.assertRaises(RuntimeError):o.apply(self.a,self.j,DRIVE)
        self.assertEqual(set(json.loads(self.j.read_text())['packages']),{PHOTO,DRIVE});self.a.apps[DRIVE].fail=False
        o.restore(self.a,self.j,DRIVE);self.assertEqual(self.a.apps[PHOTO].state,3)
    def test_prewrite_failure_preserves_legacy(self):
        o.apply(self.a,self.j,PHOTO);before=self.j.read_bytes();n=len(self.a.writes)
        with patch('tcl_oem.os.replace',side_effect=OSError('fixture')):
            with self.assertRaises(OSError):o.apply(self.a,self.j,DRIVE)
        self.assertEqual(before,self.j.read_bytes());self.assertEqual(n,len(self.a.writes))
    def test_conflicting_other_row_blocks_selected(self):
        self.apply_both();self.a.apps[PHOTO].version=2;n=len(self.a.writes)
        with self.assertRaises(RuntimeError):o.restore(self.a,self.j,DRIVE)
        self.assertEqual(n,len(self.a.writes))
    def test_unrecorded_selection_rejected(self):
        o.apply(self.a,self.j,PHOTO);n=len(self.a.writes)
        with self.assertRaises(RuntimeError):o.restore(self.a,self.j,DRIVE)
        self.assertEqual(n,len(self.a.writes))
    def test_drive_not_removable_and_requires_unique_uid(self):
        self.assertNotIn(DRIVE,removal.ALLOWED);self.a.apps[DRIVE].uid=self.a.apps[PHOTO].uid
        with self.assertRaises(RuntimeError):o.apply(self.a,self.j,DRIVE)
        self.assertFalse(self.a.writes)
    def test_partial_original_blocks_extension(self):
        o.apply(self.a,self.j,PHOTO);self.a.apps[PHOTO].state=0;n=len(self.a.writes)
        with self.assertRaises(RuntimeError):o.apply(self.a,self.j,DRIVE)
        self.assertEqual(n,len(self.a.writes));o.restore(self.a,self.j,PHOTO);self.assertFalse(self.j.exists())
    def test_wrong_device_blocks_restore(self):
        self.apply_both();self.a.dev={'serial':'other'};n=len(self.a.writes)
        with self.assertRaises(RuntimeError):o.restore(self.a,self.j)
        self.assertEqual(n,len(self.a.writes))
