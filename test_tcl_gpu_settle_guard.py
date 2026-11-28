"""Regression coverage for integration-specific settle and recovery safeguards."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import tcl_mtk_perf as m
from test_tcl_mtk_perf import HardenedMT8786FakeADB, G
from test_tcl_gpu_review_fixes import AsyncDelayFakeADB

class SettleGuard(unittest.TestCase):
    def test_last_sample_never_bypasses_second_read(self):
        with patch.object(m, 'checked', side_effect=[{'ok':True}, {'ok':False}]):
            with self.assertRaisesRegex(RuntimeError, 'did not settle'):
                m.wait_settled(None, {}, lambda s:s['ok'], attempts=1, delay=0)

    def test_pending_delete_resume_without_repeating_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            a=AsyncDelayFakeADB(2); j=Path(tmp)/'gpu.json'; a.j=j
            m.apply_gpu_intervention(a,j,G)
            a.mode='standard'; a.overlay=None; a.pending_scale=None; a.pending_countdown=3
            n=len(a.writes)
            self.assertTrue(m.restore_gpu_intervention(a,j)['restored'])
            self.assertEqual(n,len(a.writes)); self.assertIsNone(a.perf_downscale)

    def test_missing_inventory_is_not_empty_inventory(self):
        class Missing(HardenedMT8786FakeADB):
            def run(self,*a):
                if a[1:4]==('device_config','list','game_overlay'): return None
                return super().run(*a)
        with self.assertRaises(RuntimeError): m.overlay_key(Missing(),G)

    def test_user_added_during_snapshot(self):
        class Added(HardenedMT8786FakeADB):
            def run(self,*a):
                if a[1:4]==('cmd','game','list-configs'): self.other_user=True
                return super().run(*a)
        with self.assertRaises(RuntimeError): m.preview_gpu_intervention(Added(),G)
