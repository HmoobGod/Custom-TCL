import json
import tempfile
import unittest
from pathlib import Path
import tcl_mtk_perf as m
from test_tcl_mtk_perf import HardenedMT8786FakeADB, G

class OwnedGPU(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.a=HardenedMT8786FakeADB();self.j=Path(self.tmp.name)/'gpu.json';self.a.j=self.j
    def tearDown(self): self.tmp.cleanup()
    def apply(self): return m.apply_gpu_intervention(self.a,self.j,G,'0.8')
    def restore(self): return m.restore_gpu_intervention(self.a,self.j)
    def test_missing_restore_readback(self):
        self.apply();self.a.omit_game_readback=True;n=len(self.a.writes)
        with self.assertRaises(RuntimeError):self.restore()
        self.assertTrue(self.j.exists());self.assertEqual(len(self.a.writes),n);self.assertEqual(self.a.perf_downscale,'0.8')
    def test_missing_after_delete(self):
        self.apply();self.a.omit_after_delete=True
        with self.assertRaises(RuntimeError):self.restore()
        self.assertTrue(self.j.exists());self.assertIsNone(self.a.overlay)
        self.a.omit_game_readback=False;self.assertTrue(self.restore()['restored'])
    def test_preexisting_key(self):
        self.a.overlay='mode=3,downscaleFactor=0.7'
        with self.assertRaises(RuntimeError):self.apply()
        self.assertFalse(self.a.writes);self.assertFalse(self.j.exists())
    def test_external_key(self):
        self.apply();self.a.overlay='mode=2,downscaleFactor=0.8,fps=30';n=len(self.a.writes)
        with self.assertRaises(RuntimeError):self.restore()
        self.assertEqual(len(self.a.writes),n);self.assertTrue(self.j.exists())
    def test_external_other_mode(self):
        self.a.battery_downscale='0.7';self.apply();self.a.battery_downscale='0.9';n=len(self.a.writes)
        with self.assertRaises(RuntimeError):self.restore()
        self.assertEqual(len(self.a.writes),n)
    def test_ignored_overlay_recoverable(self):
        self.a.ignored_overlay=True
        with self.assertRaises(RuntimeError):self.apply()
        self.assertTrue(self.j.exists());self.assertEqual(self.a.mode,'standard');self.assertTrue(self.restore()['restored'])
    def test_multi_user(self):
        self.a.other_user=True
        with self.assertRaises(RuntimeError):self.apply()
        self.assertFalse(self.a.writes)
    def test_unknown_fields_refuse(self):
        for raw in ('', G+' interventions:', G+' interventions:\n[Name:'+G+' Modes: {2=[Game Mode:2,Scaling:0.8,Use Angle:false,Fps:,Loading Boost Duration:-1,Other:1]}]', 'No intervention found for package '+G):
            with self.assertRaises(RuntimeError):m.parse_game_config(raw,G)
        self.assertEqual(m.parse_game_config(G+' interventions:\n No intervention found for package '+G,G),{})
    def test_legacy_journal_not_reset(self):
        self.j.write_text(json.dumps({'schema':'gpu-int-2'}))
        with self.assertRaises(RuntimeError):self.restore()
        self.assertTrue(self.j.exists());self.assertFalse(self.a.writes)
    def test_no_game_reset_or_fps_write(self):
        self.apply();self.restore()
        self.assertEqual([x[1:4] for x in self.a.writes],[('device_config','put','game_overlay'),('cmd','game','mode'),('cmd','game','mode'),('device_config','delete','game_overlay')])
        self.assertEqual(self.a.mode,'standard')
