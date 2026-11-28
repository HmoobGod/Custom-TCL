import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from tcl_system import *

P, Q = sorted(APPROVED)[:2]

class Fake:
    def __init__(self):
        self.states = {P: 0, Q: 1}
        self.writes = []
        self.fail = None
        self.serial = 'synthetic'
        self.invalid = False
    def identity(self):
        return {'serial': self.serial}
    def run(self, *args):
        if args[1:3] == ('dumpsys', 'package'):
            if self.invalid:
                return 'User 0: installed=false enabled=0'
            return 'User 0: installed=true hidden=false enabled=' + str(self.states[args[-1]])
        if args[1] == 'pm':
            self.writes.append(args)
            self.states[args[-1]] = {'disable-user': 3, 'default-state': 0, 'enable': 1}[args[2]]
            if args[-1] == self.fail:
                raise RuntimeError('Injected failure after mutation')
        else:
            raise RuntimeError('Unexpected command')

class Test(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.j = Path(self.tmp.name) / 'restore.json'
        self.a = Fake()
    def tearDown(self):
        self.tmp.cleanup()
    def test_apply_restore(self):
        apply(self.a,self.j,[P,Q]); self.assertEqual(self.a.states,{P:3,Q:3})
        restore(self.a,self.j); self.assertEqual(self.a.states,{P:0,Q:1}); self.assertFalse(self.j.exists())
    def test_protected(self):
        for p in ['com.google.android.gm','com.google.android.apps.youtube.music','com.google.android.apps.youtube.kids','com.google.android.apps.wellbeing','com.google.android.gms','com.tct.onetouchbooster','com.tcl.guard']:
            with self.assertRaises(ValueError): apply(self.a,self.j,[P,p])
        self.assertFalse(self.a.writes)
    def test_duplicate(self):
        with self.assertRaises(ValueError): apply(self.a,self.j,[P,P])
    def test_missing(self):
        self.a.invalid=True
        with self.assertRaises(RuntimeError): apply(self.a,self.j,[P])
        self.assertFalse(self.a.writes)
    def test_noop(self):
        self.a.states[P]=3; self.assertEqual(apply(self.a,self.j,[P]),{}); self.assertFalse(self.j.exists())
    def test_partial(self):
        self.a.fail=Q
        with self.assertRaises(RuntimeError): apply(self.a,self.j,[P,Q])
        self.a.fail=None; restore(self.a,self.j); self.assertEqual(self.a.states,{P:0,Q:1})
    def test_conflict(self):
        apply(self.a,self.j,[P,Q]); self.a.states[Q]=2; n=len(self.a.writes)
        with self.assertRaises(RuntimeError): restore(self.a,self.j)
        self.assertEqual(len(self.a.writes),n)
    def test_tampered(self):
        apply(self.a,self.j,[P]); d=json.loads(self.j.read_text()); d['original']['com.google.android.gm']=0; self.j.write_text(json.dumps(d))
        n=len(self.a.writes)
        with self.assertRaises(ValueError): restore(self.a,self.j)
        self.assertEqual(len(self.a.writes),n)
    def test_wrong_device(self):
        apply(self.a,self.j,[P]); self.a.serial='other'
        with self.assertRaises(RuntimeError): restore(self.a,self.j)
    def test_journal_exists(self):
        apply(self.a,self.j,[P]); old=self.j.read_bytes()
        with self.assertRaises(RuntimeError): apply(self.a,self.j,[Q])
        self.assertEqual(self.j.read_bytes(),old)
    def test_memory(self):
        self.assertEqual(memory('MemTotal: 4000 kB\nMemAvailable: 2000 kB\nSwapTotal: 1000 kB\nSwapFree: 500 kB\n')['SwapUsed'],500)
        with self.assertRaises(ValueError): memory('MemTotal: 1 kB')
    def test_cpu(self):
        a=cpu_ticks('cpu  100 0 100 800 0 0 0 0 10 0\n'); b=cpu_ticks('cpu  120 0 110 870 0 0 0 0 12 0\n')
        self.assertEqual(cpu_percent(a,b),30.0)
        with self.assertRaises(ValueError): cpu_percent(b,a)
    def test_sample(self):
        class Reader:
            def identity(self): return {'serial':'fake'}
            def run(self,*a):
                if a[-1]=='/proc/stat':
                    self.n=getattr(self,'n',0)+1; return 'cpu  '+str(10*self.n)+' 0 0 '+str(90*self.n)+' 0 0 0 0\n'
                if a[-1]=='/proc/meminfo': return 'MemTotal: 4000 kB\nMemAvailable: 2000 kB\nSwapTotal: 1000 kB\nSwapFree: 500 kB\n'
                if a[-1]=='/proc/uptime': return '100.5 100.0'
                if a[-1]=='battery': return '  temperature: 300'
                if a[-1]=='/sys/devices/system/cpu/cpufreq': return 'policy0 policy4'
                if a[-1]=='/sys/class/devfreq': return 'gpu0 ../bad'
                if a[-1].endswith('scaling_governor'): return 'schedutil'
                if a[1]=='cat': return '1000000'
                raise RuntimeError('unknown')
        with patch('tcl_system.time.sleep'):
            s=sample(Reader(),1)
        self.assertEqual(s['cpu_busy_percent'],10.0); self.assertEqual(s['battery_temperature_c'],30); self.assertEqual(set(s['cpu_policies']),{'policy0','policy4'}); self.assertEqual(set(s['devfreq']),{'gpu0'}); self.assertNotIn('serial',s)

    def test_sample_denied_cpu(self):
        class Reader:
            def identity(self): return {'serial':'fake'}
            def run(self,*a):
                if a[-1]=='/proc/meminfo': return 'MemTotal: 4000 kB\nMemAvailable: 2000 kB\nSwapTotal: 1000 kB\nSwapFree: 500 kB\n'
                if a[-1]=='/proc/uptime': return '100.5 100.0'
                raise RuntimeError('permission denied')
        with patch('tcl_system.time.sleep'):
            s=sample(Reader(),1)
        self.assertIsNone(s['cpu_busy_percent']); self.assertEqual(s['memory_kib']['SwapUsed'],500)
        self.assertEqual(s['cpu_policies'],{}); self.assertEqual(s['devfreq'],{})

if __name__=='__main__': unittest.main()
