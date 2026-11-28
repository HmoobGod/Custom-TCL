import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import tcl_profiles as p
import tcl_frames as f
from test_tcl_gemini_diag import MOCK_DEXOPT

P=p.GAMES[0]
class Fake:
    def __init__(self):self.mode='standard';self.supported='standard,performance,battery';self.serial='synthetic';self.writes=[];self.fail=False;self.raw=None;self.pid='42';self.boot='00000000-0000-0000-0000-000000000000'
    def identity(self):return {'serial':self.serial,'model':'8188X','firmware':'fixture'}
    def run(self,*a):
        if a[:4]==('shell','cmd','game','list-modes'):return self.raw if self.raw is not None else f'{a[-1]} current mode: {self.mode}, available game modes: [{self.supported}]'
        if a[:4]==('shell','cmd','game','mode'):
            self.writes.append(a);self.mode=a[-2]
            if self.fail:raise RuntimeError('simulated failure after write')
            return 'ok'
        if a[-1]=='dexopt':return MOCK_DEXOPT
        if a[-1]=='/proc/sys/kernel/random/boot_id':return self.boot
        if a[1]=='pidof':return self.pid
        if a[1:3]==('dumpsys','gfxinfo'):return 'Stats since: 123ns\nTotal frames rendered: 20\nJanky frames: 2 (10%)'
        if a[1:3]==('dumpsys','activity'):return 'ServiceRecord{abc u0 com.tct.aio/.Svc}\n isForeground=true\n clientPackageName=android'
        if a[1:3]==('cmd','appops'):return 'RUN_IN_BACKGROUND: allow'
        if a[1:3]==('am','get-standby-bucket'):return '40'
        raise RuntimeError('unexpected command')

class ProfileTest(unittest.TestCase):
    def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.j=Path(self.tmp.name)/'game.json';self.a=Fake()
    def tearDown(self):self.tmp.cleanup()
    def test_query_not_setter(self):self.assertEqual(p.game_status(self.a,P)['current'],'standard');self.assertFalse(self.a.writes)
    def test_apply_restore(self):
        p.apply_game(self.a,self.j,P,'performance');self.assertEqual(self.a.mode,'performance');self.assertEqual(json.loads(self.j.read_text())['original'],'standard');p.restore_game(self.a,self.j);self.assertEqual(self.a.mode,'standard');self.assertTrue(self.j.with_suffix('.json.restored').exists())
    def test_journal_before_write(self):
        original=self.a.run
        def run(*a):
            if a[:4]==('shell','cmd','game','mode'):self.assertTrue(self.j.exists())
            return original(*a)
        self.a.run=run;p.apply_game(self.a,self.j,P,'performance')
    def test_after_failure(self):
        self.a.fail=True
        with self.assertRaises(RuntimeError):p.apply_game(self.a,self.j,P,'performance')
        self.assertTrue(self.j.exists());self.a.fail=False;p.restore_game(self.a,self.j);self.assertEqual(self.a.mode,'standard')
    def test_unsupported(self):
        self.a.supported='standard,battery'
        with self.assertRaises(RuntimeError):p.apply_game(self.a,self.j,P,'performance')
        self.assertFalse(self.a.writes);self.assertFalse(self.j.exists())
    def test_misleading_output(self):
        self.a.raw='Error: performance not supported; standard available'
        with self.assertRaises(RuntimeError):p.game_status(self.a,P)
    def test_protected_and_injection(self):
        for x in ('com.google.android.gms',P+'; reboot'):
            with self.assertRaises(ValueError):p.apply_game(self.a,self.j,x,'performance')
        self.assertFalse(self.a.writes)
    def test_noop(self):self.assertFalse(p.apply_game(self.a,self.j,P,'standard')['changed']);self.assertFalse(self.j.exists())
    def test_conflict(self):
        p.apply_game(self.a,self.j,P,'performance');self.a.mode='battery';n=len(self.a.writes)
        with self.assertRaises(RuntimeError):p.restore_game(self.a,self.j)
        self.assertEqual(len(self.a.writes),n)
    def test_wrong_serial(self):
        p.apply_game(self.a,self.j,P,'performance');self.a.serial='other'
        with self.assertRaises(RuntimeError):p.restore_game(self.a,self.j)
    def test_tampered(self):
        p.apply_game(self.a,self.j,P,'performance');d=json.loads(self.j.read_text());d['package']='com.google.android.gms';self.j.write_text(json.dumps(d));n=len(self.a.writes)
        with self.assertRaises(ValueError):p.restore_game(self.a,self.j)
        self.assertEqual(len(self.a.writes),n)
    def test_already_restored(self):p.apply_game(self.a,self.j,P,'performance');self.a.mode='standard';n=len(self.a.writes);p.restore_game(self.a,self.j);self.assertEqual(len(self.a.writes),n)
    def test_art_plan(self):self.assertTrue(p.art_plan(self.a,'com.openai.chatgpt')['candidate']);self.assertFalse(p.art_plan(self.a,'com.google.android.youtube')['candidate']);self.assertFalse(self.a.writes)
    def test_art_unknown(self):self.assertFalse(p.art_plan(self.a,'com.retroarch')['candidate'])
    def test_vendor(self):
        r=p.vendor_runtime(self.a,'com.tct.aio');self.assertEqual(r['standby_bucket'],'rare');self.assertEqual(r['visible_client_packages'],['android']);self.assertNotIn('safe_for_standby_experiment',r)
    def test_vendor_unreviewed(self):
        with self.assertRaises(ValueError):p.vendor_runtime(self.a,'com.tct.aio; reboot')
    def test_frame_delta(self):
        a=f.snapshot(self.a,P);b=copy.deepcopy(a);b.update(total=60,jank=6,time=a['time']+10);r=f.delta(a,b);self.assertEqual(r['ui_frames'],40);self.assertEqual(r['jank_percent'],10)
    def test_frame_restart(self):
        a=f.snapshot(self.a,P);b=copy.deepcopy(a);b.update(pid='43',time=a['time']+10)
        with self.assertRaises(RuntimeError):f.delta(a,b)
    def test_frame_reset(self):
        a=f.snapshot(self.a,P);b=copy.deepcopy(a);b.update(start='456',time=a['time']+10)
        with self.assertRaises(RuntimeError):f.delta(a,b)
    def test_frame_zero(self):
        a=f.snapshot(self.a,P);b=copy.deepcopy(a);b['time']+=10;self.assertIsNone(f.delta(a,b)['ui_frames_per_second'])
    def test_frame_missing_pid(self):
        self.a.pid='42 43'
        with self.assertRaises(RuntimeError):f.snapshot(self.a,P)

if __name__=='__main__':unittest.main()
