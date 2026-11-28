import unittest
import tcl_gemini_diag as d
from test_tcl_gemini_diag import FakeAdb, make_valid_responses, MOCK_DUMPSYS_TTVS

class ReviewTests(unittest.TestCase):
    def test_wrong_model_substring(self):
        r=make_valid_responses(); r['shell getprop ro.product.model']=d.AdbResult(0,'X8188X','')
        self.assertFalse(d.check_device_identity(FakeAdb(r)).gate_passed)
    def test_wrong_fingerprint_same_token(self):
        r=make_valid_responses(); r['shell getprop ro.build.fingerprint']=d.AdbResult(0,'other/8REI','')
        self.assertTrue(d.run_full_diagnostics(FakeAdb(r))['aborted'])
    def test_all_art(self):
        self.assertEqual(d.run_full_diagnostics(FakeAdb(make_valid_responses()),art_packages=None)['art_compilation']['count'],3)
    def test_empty_filter(self):
        self.assertFalse(d.collect_art_status(FakeAdb(make_valid_responses()),[])['ok'])
    def test_denied_not_absent(self):
        row=d.collect_manufacturer_dependencies(FakeAdb({}),['com.tcl.ttvs'])[0]
        self.assertIsNone(row['installed']); self.assertFalse(row['probe_ok'])
    def test_secondary_user_not_primary(self):
        raw=MOCK_DUMPSYS_TTVS.replace('installed=true hidden=false suspended=false enabled=0','installed=false hidden=false suspended=false')+'\n    User 10: installed=true enabled=1'
        row=d.parse_dumpsys_package('com.tcl.ttvs',raw)
        self.assertFalse(row.installed); self.assertEqual(row.enabled_state,'unknown')
    def test_no_counter_clear(self):
        a=FakeAdb(make_valid_responses()); d.run_full_diagnostics(a)
        self.assertFalse(any('clear' in cmd for cmd in a.calls))
    def test_dynamic_cpu_policy(self):
        r=make_valid_responses(); r['shell ls /sys/devices/system/cpu/cpufreq 2>/dev/null']=d.AdbResult(0,'policy0 policy4 ../policy9','')
        r['shell cat /sys/devices/system/cpu/cpufreq/policy4/scaling_governor']=d.AdbResult(0,'schedutil','')
        p=d.collect_mediatek_gpu_cpu_capabilities(FakeAdb(r))['policy_details']
        self.assertEqual(set(p),{'policy0','policy4'}); self.assertEqual(p['policy4']['scaling_governor'],'schedutil')
    def test_unrecognized_art(self):
        r=make_valid_responses(); r['shell dumpsys package dexopt']=d.AdbResult(0,'Permission Denial','')
        self.assertFalse(d.collect_art_status(FakeAdb(r))['ok'])
    def test_unreviewed_manufacturer(self):
        a=FakeAdb({})
        with self.assertRaises(ValueError): d.collect_manufacturer_dependencies(a,['com.tcl.ttvs; reboot'])
        self.assertFalse(a.calls)
    def test_devfreq_discovery(self):
        r=make_valid_responses(); r['shell ls /sys/class/devfreq 2>/dev/null']=d.AdbResult(0,'13040000.mali mtk-dvfsrc-devfreq bad;cmd ../x','')
        r['shell cat /sys/class/devfreq/13040000.mali/available_frequencies']=d.AdbResult(0,'100000000 200000000','')
        nodes=d.collect_mediatek_gpu_cpu_capabilities(FakeAdb(r))['devfreq_details']
        self.assertEqual(set(nodes),{'13040000.mali','mtk-dvfsrc-devfreq'})
        self.assertEqual(nodes['13040000.mali']['hint'],'possible_gpu')
        self.assertEqual(nodes['mtk-dvfsrc-devfreq']['hint'],'unclassified')
        self.assertEqual(nodes['13040000.mali']['fields_reported']['available_frequencies'],'100000000 200000000')
