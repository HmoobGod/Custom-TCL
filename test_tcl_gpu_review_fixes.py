"""Regression tests for Gemini PR11 independent review fixes."""
import json
import tempfile
import unittest
from pathlib import Path

import tcl_mtk_perf as m
from test_tcl_mtk_perf import HardenedMT8786FakeADB, G


class AsyncDelayFakeADB(HardenedMT8786FakeADB):
    def __init__(self, delay_reads=2):
        super().__init__()
        self.delay_reads = delay_reads
        self.pending_scale = None
        self.pending_countdown = 0

    def run(self, *a):
        if a[1:4] == ('device_config', 'put', 'game_overlay'):
            assert self.j.exists()
            self.writes.append(a)
            self.overlay = a[-1]
            self.pending_scale = self.overlay.split('=')[-1]
            self.pending_countdown = self.delay_reads
            return ''
        if a[1:4] == ('device_config', 'delete', 'game_overlay'):
            assert self.j.exists()
            self.writes.append(a)
            self.overlay = None
            self.pending_scale = None
            self.pending_countdown = self.delay_reads
            return ''
        if a[1:4] == ('cmd', 'game', 'list-configs'):
            if self.pending_countdown > 0:
                self.pending_countdown -= 1
                if self.pending_countdown == 0:
                    self.perf_downscale = self.pending_scale
            return super().run(*a)
        return super().run(*a)


class PR11ReviewFixesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.j = Path(self.tmp.name) / 'gpu.json'
        self._orig_delay = m.SETTLE_DELAY_SEC
        m.SETTLE_DELAY_SEC = 0.0

    def tearDown(self):
        m.SETTLE_DELAY_SEC = self._orig_delay
        self.tmp.cleanup()

    def test_unsupported_original_mode_refused_before_journal_or_write(self):
        a = HardenedMT8786FakeADB()
        a.mode = 'unsupported'
        a.supported = ['unsupported', 'standard']
        a.j = self.j
        with self.assertRaises(RuntimeError):
            m.preview_gpu_intervention(a, G, '0.8')
        with self.assertRaises(RuntimeError):
            m.apply_gpu_intervention(a, self.j, G, '0.8')
        self.assertFalse(self.j.exists())
        self.assertFalse(a.writes)

    def test_async_device_config_propagation_settles_on_apply_and_restore(self):
        a = AsyncDelayFakeADB(delay_reads=2)
        a.j = self.j
        res = m.apply_gpu_intervention(a, self.j, G, '0.8')
        self.assertTrue(res['changed'])
        self.assertEqual(a.mode, 'performance')
        rest = m.restore_gpu_intervention(a, self.j)
        self.assertTrue(rest['restored'])
        self.assertEqual(a.mode, 'standard')
        self.assertIsNone(a.overlay)
        self.assertFalse(self.j.exists())

    def test_overlay_key_handles_blank_lines_crlf_and_unrelated_keys(self):
        class RealAdbGrammarFake(HardenedMT8786FakeADB):
            def run(self, *a):
                if a[1:4] == ('device_config', 'list', 'game_overlay'):
                    return 'com.vendor.game/custom:key=mode=2,downscaleFactor=0.9\r\n\r\n'
                if a[1:4] == ('device_config', 'get', 'game_overlay'):
                    return 'null\r\n'
                return super().run(*a)

        self.assertIsNone(m.overlay_key(RealAdbGrammarFake(), G))

    def test_overlay_key_refuses_permission_denial_and_duplicate_keys(self):
        class DeniedFake(HardenedMT8786FakeADB):
            def run(self, *a):
                if a[1:4] == ('device_config', 'list', 'game_overlay'):
                    return 'SecurityException: Permission Denial'
                return super().run(*a)

        with self.assertRaises(RuntimeError):
            m.overlay_key(DeniedFake(), G)

        class DupFake(HardenedMT8786FakeADB):
            def run(self, *a):
                if a[1:4] == ('device_config', 'list', 'game_overlay'):
                    return f'{G}=mode=2,downscaleFactor=0.8\n{G}=mode=2,downscaleFactor=0.7\n'
                return super().run(*a)

        with self.assertRaises(RuntimeError):
            m.overlay_key(DupFake(), G)

    def test_restore_rejects_malformed_baseline_and_corrupt_json(self):
        a = HardenedMT8786FakeADB()
        a.j = self.j
        self.j.write_text('{bad json', encoding='utf-8')
        with self.assertRaises(RuntimeError):
            m.restore_gpu_intervention(a, self.j)
        self.assertFalse(a.writes)

        self.j.write_text(
            json.dumps({
                'schema': 'gpu-overlay-1',
                'device': a.identity(),
                'package': G,
                'pin': {'uid': 10123, 'version': '100', 'path': a.path, 'enabled': 0},
                'original_mode': 'standard',
                'baseline': {'9': {'scale': '0.7'}},
                'scale': '0.8',
            }),
            encoding='utf-8',
        )
        with self.assertRaises(RuntimeError):
            m.restore_gpu_intervention(a, self.j)
        self.assertFalse(a.writes)


if __name__ == '__main__':
    unittest.main()
