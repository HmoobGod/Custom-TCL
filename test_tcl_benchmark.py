import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import tcl_benchmark as b
from tcl_gui import overview

class Fake:
    serial='fixture'
    def identity(self):return {'serial':self.serial,'model':'8188X','firmware':'fixture'}
    def run(self,*args):
        if args[-1]=='/proc/sys/kernel/random/boot_id':return '00000000-0000-0000-0000-000000000000'
        if args[-1]=='battery':return 'AC powered: false\nUSB powered: true\nWireless powered: false'
        if args[1]=='settings':return '1'
        if args[1]=='dumpsys':return 'User 0: installed=true enabled=0'
        raise RuntimeError('Unknown command')

def report(profile='before',start=100):
    c=b.context(Fake());return {'schema':1,'device_token':'test','firmware':'fixture','count':3,'seconds':5,'workload':'idle','profile':profile,'context_start':copy.deepcopy(c),'context_end':copy.deepcopy(c),'samples':[{'uptime_seconds':start+i*5,'interval_seconds':5,'available_ram_mib':100+i,'swap_used_mib':20,'cpu_busy_percent':10,'battery_temperature_c':30} for i in range(3)]}

class BenchmarkTests(unittest.TestCase):
    def test_match(self):
        a,before=report(),report('after',120); before['samples'][1]['available_ram_mib']=130
        r=b.compare(a,before); self.assertTrue(r['matched_context']);self.assertEqual(r['metrics']['available_ram_mib']['observed_delta'],1)
    def test_reboot(self):
        a,z=report(),report('after',120);z['context_start']['boot_id']='10000000-0000-0000-0000-000000000000';self.assertFalse(b.compare(a,z)['matched_context'])
    def test_workload_mismatch(self):
        a,z=report(),report('after',120);z['workload']='game';self.assertFalse(b.compare(a,z)['matched_context'])
    def test_thermal(self):
        a,z=report(),report('after',120);z['samples'][1]['battery_temperature_c']=34;self.assertFalse(b.compare(a,z)['matched_context'])
    def test_unknown_power(self):
        a,z=report(),report('after',120);z['context_end']['power']['USB powered']=None;self.assertFalse(b.compare(a,z)['matched_context'])
    def test_null_cpu(self):
        a,z=report(),report('after',120);z['samples'][1]['cpu_busy_percent']=None;self.assertIsNone(b.compare(a,z)['metrics']['cpu_busy_percent']['observed_delta'])
    def test_malformed(self):
        for value in (float('nan'),True,-1):
            a=report();a['samples'][0]['cpu_busy_percent']=value
            with self.assertRaises(ValueError):b.validate(a)
    def test_nonmonotonic(self):
        a=report();a['samples'][1]['uptime_seconds']=100
        with self.assertRaises(ValueError):b.validate(a)
    def test_gap(self):self.assertFalse(b.compare(report(),report('after',500))['matched_context'])
    def test_save_exclusive(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'private.json';b.save_report(p,report());self.assertEqual(b.load(p)['workload'],'idle')
            with self.assertRaises(FileExistsError):b.save_report(p,{})
    def test_collect(self):
        rows=[{'uptime_seconds':100+i*5,'interval_seconds':5,'memory_kib':{'MemAvailable':102400,'SwapUsed':2048},'cpu_busy_percent':10,'battery_temperature_c':30} for i in range(3)]
        with patch('tcl_benchmark.sample',side_effect=rows):r=b.collect(Fake(),'idle','before',3,5)
        self.assertEqual(len(r['samples']),3);self.assertNotIn('fixture',r['device_token']);self.assertEqual(b.validate(r),r)
    def test_count(self):
        with self.assertRaises(ValueError):b.collect(Fake(),'idle','before',2,5)
    def test_overview(self):
        with patch('tcl_gui.preview',return_value={'window_animation_scale':'1'}):r=overview(Fake())
        self.assertEqual(len(r['packages']),13);self.assertNotIn('serial',r)

if __name__=='__main__':unittest.main()
