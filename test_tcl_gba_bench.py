import copy
import unittest
from unittest.mock import patch
import tcl_gba_bench as b
import tcl_vendor_evidence as v
from tcl_profiles import GAMES
P=GAMES[0]
def snap(u):
    return {'identity':{'serial':'fake','firmware':'fixture'},'context':{'boot_id':'00000000-0000-0000-0000-000000000000','power':{k:False for k in ('AC powered','USB powered','Wireless powered')},'settings':{k:'1' for k in ('screen_brightness','screen_brightness_mode','low_power','peak_refresh_rate','min_refresh_rate')},'temperature_c':30,'thermal_status':0,'pid':'42','uptime_seconds':u}}
def run(i,mode='fast_forward',profile='before',advance=30,kind='game_clock_seconds'):
    return b.make_run(P,kind,'frame driven clock','same scene','same config',profile,mode,advance,30,.5,snap(100+i*50),snap(140+i*50))
def groups():return ([run(i,'normal','cal') for i in range(3)],[run(i,advance=90) for i in range(3,6)],[run(i,profile='after',advance=120) for i in range(6,9)])
class GBA(unittest.TestCase):
    def test_compare(self):
        r=b.compare(*groups());self.assertTrue(r['matched_context']);self.assertAlmostEqual(r['observed_change_percent'],100/3);self.assertIsNone(r['trials'][0][0]['core_frames_per_second'])
    def test_native_counter(self):self.assertAlmostEqual(b.rate(run(0,advance=3600,kind='verified_core_frames'))['core_frames_per_second'],120)
    def test_invalid_number(self):
        for x in (float('nan'),float('inf'),True,0,-1):
            with self.assertRaises(ValueError):run(0,advance=x)
    def test_unknown_context(self):
        c,a,z=groups();z[0]['end']['context']['thermal_status']=None;self.assertFalse(b.compare(c,a,z)['matched_context'])
    def test_unknown_power(self):
        c,a,z=groups();z[0]['end']['context']['power']['USB powered']=None;self.assertFalse(b.compare(c,a,z)['matched_context'])
    def test_reboot(self):
        c,a,z=groups();z[0]['end']['context']['boot_id']='11111111-0000-0000-0000-000000000000';self.assertFalse(b.compare(c,a,z)['matched_context'])
    def test_calibration(self):
        c,a,z=groups();c[0]['advance']=60;self.assertFalse(b.compare(c,a,z)['matched_context'])
    def test_pid(self):
        c,a,z=groups();z[0]['end']['context']['pid']='43';self.assertFalse(b.compare(c,a,z)['matched_context'])
    def test_overlap(self):
        c,a,z=groups();z[1]=copy.deepcopy(z[0]);self.assertFalse(b.compare(c,a,z)['matched_context'])
    def test_different_config(self):
        c,a,z=groups();z[0]['config']='new ROM';self.assertFalse(b.compare(c,a,z)['matched_context'])
    def test_different_mode(self):
        c,a,z=groups();z[0]['mode']='normal';self.assertFalse(b.compare(c,a,z)['matched_context'])
    def test_thermal(self):
        c,a,z=groups();z[0]['end']['context']['temperature_c']=34;self.assertFalse(b.compare(c,a,z)['matched_context'])
    def test_vendor_unknown(self):
        for raw in ('','Permission Denial','nonsense'):
            self.assertIsNone(v.mentions(raw,'com.tct.aio','alarm'))
    def test_vendor_exact(self):
        raw='Alarm Stats:\nAlarm{1 com.tct.aio}\nAlarm{2 com.tct.aio.resources}\nAlarm{3 fakecom.tct.aio}'
        self.assertEqual(v.mentions(raw,'com.tct.aio','alarm'),1)
    def test_vendor_no_authorization(self):
        class Fake:
            def identity(self):return {'serial':'fake'}
        with patch('tcl_vendor_evidence.optional',return_value=None),patch('tcl_vendor_evidence.vendor_runtime',return_value={}):
            r=v.collect(Fake(),['com.tcl.guard','com.tct.aio']);self.assertEqual(r['records'][0]['classification'],'protected');self.assertFalse(r['records'][1]['disable_authorized'])
    def test_hex(self):
        self.assertEqual(b.hex_advance('000000FF','00000101'),2)
        for a,z in [('FFFFFFFF','00000001'),('x','00000001'),('00000001','00000001')]:
            with self.assertRaises(ValueError): b.hex_advance(a,z)
    def test_vblank_not_core(self):
        r=b.rate(run(0,advance=3600,kind='vblank_counter'));self.assertEqual(r['vblank_events_per_second'],120);self.assertIsNone(r['core_frames_per_second'])
    def test_config(self):
        r=b.audit_config('video_threaded = "true"\nvideo_threaded = "false"\nrewind_enable = "true"\n');self.assertEqual(r['video_threaded']['status'],'ambiguous');self.assertEqual(r['rewind_enable']['value'],'true');self.assertIsNone(r['video_driver']['value'])
if __name__=='__main__':unittest.main()
