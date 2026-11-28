import json
import tempfile
import unittest
from pathlib import Path

import tcl_mtk_perf as m
from tcl_profiles import GAMES

G = GAMES[0]


class MT8786FakeADB:
    def __init__(self):
        self.serial = 'fixture'
        self.writes = []
        self.mode = 'standard'
        self.supported = ['standard', 'performance', 'battery']
        self.downscale = None
        self.fps = None
        self.thermal = '0'
        self.fixed_perf = False
        self.fixed_perf_ignored = False
        self.refresh_rates = 'fps=60.0 fps=90.0'
        self.j = None

    def identity(self):
        return {
            'serial': self.serial,
            'firmware': 'TCL/8188X2_CA/Venus_WF_NA_OM:14/UP1A.231005.007/8REI:user/release-keys',
            'model': '8188X',
        }

    def run(self, *a):
        if a[1] == 'getprop':
            return {'ro.board.platform': 'mt6768', 'ro.hardware': 'mt6768', 'ro.soc.model': 'MT8786V/N'}.get(a[2], '')
        if a[1:3] == ('ls', '/sys/devices/system/cpu/cpufreq'):
            return 'policy0 policy6'
        if a[1] == 'cat' and '/cpufreq/policy0/' in a[2]:
            return {
                'related_cpus': '0 1 2 3 4 5',
                'scaling_governor': 'schedutil',
                'scaling_available_governors': 'schedutil performance powersave',
                'scaling_min_freq': '500000',
                'scaling_cur_freq': '1200000',
                'scaling_max_freq': '1800000',
                'cpuinfo_max_freq': '1800000',
            }[a[2].rsplit('/', 1)[-1]]
        if a[1] == 'cat' and '/cpufreq/policy6/' in a[2]:
            return {
                'related_cpus': '6 7',
                'scaling_governor': 'schedutil',
                'scaling_available_governors': 'schedutil performance powersave',
                'scaling_min_freq': '774000',
                'scaling_cur_freq': '1500000',
                'scaling_max_freq': '2000000',
                'cpuinfo_max_freq': '2000000',
            }[a[2].rsplit('/', 1)[-1]]
        if a[1:3] == ('dumpsys', 'gpu'):
            return 'GLES: ARM, Mali-G52 MC2, OpenGL ES 3.2 v1.r38p1\nVulkan: 1.1\n'
        if a[1:3] == ('ls', '/sys/class/devfreq'):
            return '13040000.mali'
        if a[1] == 'cat' and a[2] == '/sys/module/ged/parameters/gx_game_mode':
            return '0'
        if a[1:3] == ('dumpsys', 'thermalservice'):
            return f'Thermal Status:\n  Current Status: {self.thermal}\n'
        if a[1:3] == ('dumpsys', 'power'):
            return f'Power Manager State:\n  mFixedPerformanceModeEnabled={str(self.fixed_perf).lower()}\n'
        if a[1:3] == ('dumpsys', 'display'):
            return f'DisplayModeRecord{{id=1, width=800, height=1340, {self.refresh_rates}}}\n'
        if a[1:3] == ('service', 'list'):
            return '1 vendor.mediatek.hardware.mtkpower.IMtkPower/default\n2 game\n'
        if a[1:4] == ('cmd', 'game', 'list-modes'):
            p = a[4]
            return f'{p} current mode: {self.mode}, available game modes: [{", ".join(self.supported)}]'
        if a[1:3] == ('dumpsys', 'game'):
            parts = []
            if self.downscale is not None:
                parts.append(f'downscaleFactor={self.downscale}')
            if self.fps is not None:
                parts.append(f'fps={self.fps}')
            return f'GameManagerService:\n  {G}: mode={self.mode} {" ".join(parts)}\n'
        if a[1:4] == ('cmd', 'game', 'set'):
            assert self.j.exists()
            self.writes.append(a)
            if '--downscale' in a:
                self.downscale = a[a.index('--downscale') + 1]
            if '--fps' in a:
                self.fps = int(a[a.index('--fps') + 1])
            return ''
        if a[1:4] == ('cmd', 'game', 'mode'):
            assert self.j.exists()
            self.writes.append(a)
            self.mode = a[6]
            return ''
        if a[1:4] == ('cmd', 'game', 'reset'):
            assert self.j.exists()
            self.writes.append(a)
            self.downscale = None
            self.fps = None
            self.mode = 'standard'
            return ''
        if a[1:4] == ('cmd', 'power', 'set-fixed-performance-mode-enabled'):
            assert self.j.exists()
            self.writes.append(a)
            if not self.fixed_perf_ignored:
                self.fixed_perf = a[4] == 'true'
            return ''
        raise AssertionError(a)


class MT8786PerfTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.a = MT8786FakeADB()

    def tearDown(self):
        self.tmp.cleanup()

    def test_probe_mt8786_readonly(self):
        rep = m.probe_mt8786(self.a, [G])
        self.assertFalse(self.a.writes)
        self.assertEqual(rep['soc']['soc_model'], 'MT8786V/N')
        self.assertEqual(rep['cpu_clusters']['policy0']['cpuinfo_max_freq_khz'], 1800000)
        self.assertEqual(rep['cpu_clusters']['policy6']['cpuinfo_max_freq_khz'], 2000000)
        self.assertIn('Mali-G52', rep['gpu']['gles_line'])
        self.assertEqual(rep['display_refresh_rates_hz'], [60, 90])
        self.assertEqual(rep['recommended_fps_caps'], [30, 45, 60, 90])
        self.assertEqual(rep['thermal_status'], 'NONE')
        self.assertTrue(rep['fixed_performance_safe_to_test'])
        self.assertTrue(rep['hal_presence']['mtkpower_hal'])
        self.assertTrue(rep['game_mode_compatibility'][G]['supported'])

    def test_strict_parsers_fail_closed(self):
        with self.assertRaises(RuntimeError):
            m.parse_thermal_status('Permission Denial')
        with self.assertRaises(RuntimeError):
            m.parse_thermal_status('Current Status: 0\nCurrent Status: 1\n')
        with self.assertRaises(RuntimeError):
            m.parse_fixed_perf_state('Power Manager State:\n  no field here\n')
        with self.assertRaises(RuntimeError):
            m.parse_fixed_perf_state('mFixedPerformanceModeEnabled=true mFixedPerformanceModeEnabled=false')

    def test_gpu_intervention_apply_and_restore_roundtrip(self):
        j = Path(self.tmp.name) / 'gpu.json'
        self.a.j = j
        prev = m.preview_gpu_intervention(self.a, G, '0.8', 60)
        self.assertFalse(self.a.writes)
        self.assertEqual(prev['original_mode'], 'standard')

        res = m.apply_gpu_intervention(self.a, j, G, '0.8', 60)
        self.assertTrue(res['changed'])
        self.assertEqual(self.a.mode, 'performance')
        self.assertEqual(self.a.downscale, '0.8')
        self.assertEqual(self.a.fps, 60)
        self.assertTrue(j.exists())

        restored = m.restore_gpu_intervention(self.a, j)
        self.assertTrue(restored['restored'])
        self.assertFalse(j.exists())
        self.assertEqual(self.a.mode, 'standard')
        self.assertIsNone(self.a.downscale)
        self.assertIsNone(self.a.fps)

    def test_gpu_intervention_rejects_bad_scale_fps_and_external_mode(self):
        j = Path(self.tmp.name) / 'gpu.json'
        self.a.j = j
        with self.assertRaises(ValueError):
            m.preview_gpu_intervention(self.a, G, '0.5')
        self.a.refresh_rates = 'fps=60.0'
        with self.assertRaises(RuntimeError):
            m.preview_gpu_intervention(self.a, G, '0.8', 45)
        self.a.refresh_rates = 'fps=60.0 fps=90.0'
        m.apply_gpu_intervention(self.a, j, G, '0.7')
        self.a.mode = 'battery'
        n = len(self.a.writes)
        with self.assertRaises(RuntimeError):
            m.restore_gpu_intervention(self.a, j)
        self.assertEqual(len(self.a.writes), n)

    def test_gpu_operation_conflicts_with_game_journal(self):
        folder = Path(self.tmp.name)
        (folder / 'TCL-game-restore.json').write_text('{}', encoding='utf-8')
        with self.assertRaises(RuntimeError):
            m.gpu_operation(self.a, folder, 'apply', G, '0.8')
        self.assertFalse(self.a.writes)

    def test_fixed_perf_thermal_gate_and_roundtrip(self):
        j = Path(self.tmp.name) / 'fp.json'
        self.a.j = j
        # Refuse when thermal status is MODERATE (2)
        self.a.thermal = '2'
        with self.assertRaises(RuntimeError):
            m.apply_fixed_perf(self.a, j)
        self.assertFalse(j.exists())
        self.assertFalse(self.a.writes)

        # Succeed when thermal status is NONE (0)
        self.a.thermal = '0'
        res = m.apply_fixed_perf(self.a, j)
        self.assertTrue(res['changed'])
        self.assertTrue(self.a.fixed_perf)
        self.assertTrue(j.exists())

        rest = m.restore_fixed_perf(self.a, j)
        self.assertTrue(rest['restored'])
        self.assertFalse(self.a.fixed_perf)
        self.assertFalse(j.exists())

    def test_fixed_perf_unsupported_readback_fails_closed(self):
        j = Path(self.tmp.name) / 'fp.json'
        self.a.j = j
        self.a.fixed_perf_ignored = True
        with self.assertRaises(RuntimeError):
            m.apply_fixed_perf(self.a, j)
        self.assertTrue(j.exists())
        self.a.fixed_perf_ignored = False
        rest = m.restore_fixed_perf(self.a, j)
        self.assertTrue(rest['restored'])
        self.assertFalse(j.exists())


if __name__ == '__main__':
    unittest.main()
