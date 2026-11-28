import json
import tempfile
import unittest
from pathlib import Path

import tcl_mtk_perf as m
from tcl_profiles import GAMES

G = GAMES[0]


class HardenedMT8786FakeADB:
    def __init__(self):
        self.serial = 'fixture'
        self.writes = []
        self.mode = 'standard'
        self.supported = ['standard', 'performance', 'battery']
        self.perf_downscale = None
        self.perf_fps = None
        self.battery_downscale = None
        self.omit_game_readback = False
        self.extra_game_lines = []
        self.thermal = '0'
        self.fixed_perf = False
        self.refresh_rates = 'fps=60.0 fps=90.0'
        self.version = '100'
        self.uid = 10123
        self.path = '/data/app/~~abc/com.fastemulator.gba-xyz'
        self.j = None
        self.overlay = None
        self.ignored_overlay = False
        self.other_user = False
        self.omit_after_delete = False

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
            return f'DisplayModeRecord{{id=1, width=800, height=1340, {self.refresh_rates}}}\n' if self.refresh_rates else ''
        if a[1:3] == ('service', 'list'):
            return '1 vendor.mediatek.hardware.mtkpower.IMtkPower/default\n2 game\n'
        if a[1:4] == ('pm','list','users'):
            return 'Users:\n  UserInfo{0:Owner:13} running' + ('\n  UserInfo{10:Other:10}' if self.other_user else '')
        if a[1:4] == ('device_config','list','game_overlay'):
            return '' if self.overlay is None else G+'='+self.overlay
        if a[1:4] == ('device_config','get','game_overlay'):
            return 'null' if self.overlay is None else self.overlay
        if a[1:4] == ('device_config','put','game_overlay'):
            assert self.j.exists();self.writes.append(a);self.overlay=a[-1]
            if not self.ignored_overlay:self.perf_downscale=self.overlay.split('=')[-1]
            return ''
        if a[1:4] == ('device_config','delete','game_overlay'):
            assert self.j.exists();self.writes.append(a);self.overlay=None;self.perf_downscale=None
            if self.omit_after_delete:self.omit_game_readback=True
            return ''
        if a[1:4] == ('cmd','game','list-configs'):
            if self.omit_game_readback:return ''
            rows=[]
            if self.perf_downscale is not None or self.perf_fps is not None:
                rows.append(f'2=[Game Mode:2,Scaling:{self.perf_downscale or "-1.0"},Use Angle:false,Fps:{self.perf_fps or ""},Loading Boost Duration:-1]')
            if self.battery_downscale is not None:
                rows.append(f'3=[Game Mode:3,Scaling:{self.battery_downscale},Use Angle:false,Fps:,Loading Boost Duration:-1]')
            return G+' interventions:\n[Name:'+G+' Modes: {'+', '.join(rows)+'}]'
        if a[1:4] == ('pm', 'list', 'packages'):
            return f'package:{G} uid:{self.uid}\npackage:com.retroarch uid:10124\npackage:com.retroarch.aarch64 uid:10125'
        if a[1:3] == ('dumpsys', 'package'):
            pkg = a[-1]
            return (
                f'Package [{pkg}] (x):\n'
                f'  versionCode={self.version} minSdk=24 targetSdk=34\n'
                f'  codePath={self.path}\n'
                f'  User 0: installed=true hidden=false suspended=false enabled=0\n'
            )
        if a[1:4] == ('cmd', 'game', 'list-modes'):
            p = a[4]
            return f'{p} current mode: {self.mode}, available game modes: [{", ".join(self.supported)}]'
        if a[1:3] == ('dumpsys', 'game'):
            lines = ['GameManagerService:']
            if not self.omit_game_readback:
                if self.perf_downscale is not None or self.perf_fps is not None:
                    parts = ['mode=performance']
                    if self.perf_downscale is not None:
                        parts.append(f'downscaleFactor={self.perf_downscale}')
                    if self.perf_fps is not None:
                        parts.append(f'fps={self.perf_fps}')
                    lines.append(f'  {G}: ' + ' '.join(parts))
                if self.battery_downscale is not None:
                    lines.append(f'  {G}: mode=battery downscaleFactor={self.battery_downscale}')
            lines.extend(self.extra_game_lines)
            return '\n'.join(lines) + '\n'
        if a[1:4] == ('cmd', 'game', 'set'):
            assert self.j.exists()
            self.writes.append(a)
            if '--downscale' in a:
                self.perf_downscale = a[a.index('--downscale') + 1]
            return ''
        if a[1:4] == ('cmd', 'game', 'mode'):
            assert self.j.exists()
            self.writes.append(a)
            self.mode = a[6]
            return ''
        if a[1:4] == ('cmd', 'game', 'reset'):
            assert self.j.exists()
            assert '--mode' in a and a[a.index('--mode') + 1] == 'performance'
            self.writes.append(a)
            self.perf_downscale = None
            self.perf_fps = None
            return ''
        raise AssertionError(a)


class HardenedMT8786PerfTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.a = HardenedMT8786FakeADB()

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
        self.assertEqual(rep['valid_fps_caps'], [30, 45, 60, 90])
        self.assertEqual(rep['thermal_status'], 'NONE')
        self.assertTrue(rep['service_hints']['mtkpower_service_listed'])

    def test_counterexample_1_preexisting_override_refused_and_battery_mode_preserved(self):
        j = Path(self.tmp.name) / 'gpu.json'
        self.a.j = j
        self.a.perf_downscale = '0.9'
        self.a.perf_fps = 30
        with self.assertRaises(RuntimeError):
            m.apply_gpu_intervention(self.a, j, G, '0.8')
        self.assertFalse(self.a.writes)
        self.assertFalse(j.exists())

        # Preexisting battery-mode override is allowed and preserved by mode-scoped reset
        self.a.perf_downscale = None
        self.a.perf_fps = None
        self.a.battery_downscale = '0.7'
        m.apply_gpu_intervention(self.a, j, G, '0.8')
        m.restore_gpu_intervention(self.a, j)
        self.assertEqual(self.a.battery_downscale, '0.7')
        self.assertIsNone(self.a.perf_downscale)

    def test_counterexample_2_external_edit_and_package_pin_refused_on_restore(self):
        j = Path(self.tmp.name) / 'gpu.json'
        self.a.j = j
        m.apply_gpu_intervention(self.a, j, G, '0.8')

        # External downscale edit to 0.7 -> refuse without writes
        self.a.perf_downscale = '0.7'
        n = len(self.a.writes)
        with self.assertRaises(RuntimeError):
            m.restore_gpu_intervention(self.a, j)
        self.assertEqual(len(self.a.writes), n)
        self.a.perf_downscale = '0.8'

        # External FPS edit -> refuse without writes
        self.a.perf_fps = 30
        with self.assertRaises(RuntimeError):
            m.restore_gpu_intervention(self.a, j)
        self.assertEqual(len(self.a.writes), n)
        self.a.perf_fps = None

        # Package version change -> refuse without writes
        self.a.version = '101'
        with self.assertRaises(RuntimeError):
            m.restore_gpu_intervention(self.a, j)
        self.assertEqual(len(self.a.writes), n)
        self.a.version = '100'

        # Clean restore succeeds once state matches recorded pin/target
        res = m.restore_gpu_intervention(self.a, j)
        self.assertTrue(res['restored'])
        self.assertFalse(j.exists())

    def test_counterexample_3_missing_readback_rejected_and_exact_package_boundary(self):
        j = Path(self.tmp.name) / 'gpu.json'
        self.a.j = j
        self.a.omit_game_readback = True
        with self.assertRaises(RuntimeError):
            m.apply_gpu_intervention(self.a, j, G, '0.8')
        self.assertFalse(j.exists())
        self.assertFalse(self.a.writes)

        # Exact package token boundary: com.retroarch must NOT match com.retroarch.aarch64
        dump = 'com.retroarch.aarch64 interventions:\n[Name:com.retroarch.aarch64 Modes: {2=[Game Mode:2,Scaling:0.7,Use Angle:false,Fps:,Loading Boost Duration:-1]}]'
        with self.assertRaises(RuntimeError):m.parse_game_config(dump,'com.retroarch')
        self.assertEqual(m.parse_game_config(dump,'com.retroarch.aarch64')['2']['scale'],'0.7')

    def test_counterexample_4_unknown_display_returns_no_fps_caps(self):
        self.assertEqual(m.valid_fps_caps([]), [])
        self.a.refresh_rates = ''
        rep = m.probe_mt8786(self.a, [G])
        self.assertIsNone(rep['display_refresh_rates_hz'])
        self.assertEqual(rep['valid_fps_caps'], [])

    def test_counterexample_5_contradictory_thermal_status_fails_closed(self):
        with self.assertRaises(RuntimeError):
            m.parse_thermal_status('Current Status: 0\nCurrent Status: SEVERE\n')
        with self.assertRaises(RuntimeError):
            m.parse_thermal_status('Current Status: 0\nCurrent Status: 1\n')
        with self.assertRaises(RuntimeError):
            m.parse_thermal_status('Permission Denial')
        self.assertEqual(m.parse_thermal_status('Current Status: 0\n'), 'NONE')
        self.assertEqual(m.parse_thermal_status('Current Status: LIGHT\n'), 'LIGHT')

    def test_gpu_intervention_full_apply_and_scoped_restore_roundtrip(self):
        j = Path(self.tmp.name) / 'gpu.json'
        self.a.j = j
        prev = m.preview_gpu_intervention(self.a, G, '0.8')
        self.assertFalse(self.a.writes)
        self.assertEqual(prev['pin']['uid'], 10123)

        res = m.apply_gpu_intervention(self.a, j, G, '0.8')
        self.assertTrue(res['changed'])
        d = json.loads(j.read_text(encoding='utf-8'))
        self.assertEqual(d['schema'], 'gpu-overlay-1')
        self.assertEqual(d['pin']['version'], '100')
        self.assertEqual(res['readback']['2']['scale'], '0.8')

        rest = m.restore_gpu_intervention(self.a, j)
        self.assertTrue(rest['restored'])
        self.assertFalse(j.exists())
        self.assertEqual(self.a.mode, 'standard')
        self.assertIsNone(self.a.perf_downscale)

    def test_gpu_operation_conflicts_with_game_journal(self):
        folder = Path(self.tmp.name)
        (folder / 'TCL-game-restore.json').write_text('{}', encoding='utf-8')
        with self.assertRaises(RuntimeError):
            m.gpu_operation(self.a, folder, 'apply', G, '0.8')
        self.assertFalse(self.a.writes)

    def test_gpu_intervention_rejects_bad_scale_and_external_mode(self):
        j = Path(self.tmp.name) / 'gpu.json'
        self.a.j = j
        with self.assertRaises(ValueError):
            m.preview_gpu_intervention(self.a, G, '0.5')
        m.apply_gpu_intervention(self.a, j, G, '0.7')
        self.a.mode = 'battery'
        n = len(self.a.writes)
        with self.assertRaises(RuntimeError):
            m.restore_gpu_intervention(self.a, j)
        self.assertEqual(len(self.a.writes), n)

    def test_no_indefinite_fixed_perf_mutation_exposed(self):
        self.assertFalse(hasattr(m, 'apply_fixed_perf'))
        self.assertFalse(hasattr(m, 'fixed_perf_operation'))
        self.assertFalse(m.parse_fixed_perf_state('mFixedPerformanceModeEnabled=false'))


if __name__ == '__main__':
    unittest.main()
