import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import tcl_gba_workbench as w
import build_windows as bw
from test_tcl_gba_bench import snap, P

class Workbench(unittest.TestCase):
    def test_clone(self):
        with tempfile.TemporaryDirectory() as d:
            a,b=Path(d)/'orig.cfg',Path(d)/'copy.cfg';raw=b'# comment\r\nvideo_threaded = "false"\r\nrewind_enable = "true"\r\n';a.write_bytes(raw)
            w.clone_config(a,b,'video_threaded','true');self.assertEqual(a.read_bytes(),raw);self.assertEqual(b.read_bytes(),raw.replace(b'"false"',b'"true"'))
            with self.assertRaises(FileExistsError):w.clone_config(a,b,'video_threaded','true')
    def test_invalid(self):
        with tempfile.TemporaryDirectory() as d:
            a,b=Path(d)/'orig.cfg',Path(d)/'copy.cfg'
            for content in ('#include "a"\nvideo_threaded = "false"','video_threaded = "false"\nvideo_threaded = "true"','video_threaded = false','video_threaded = "true"'):
                a.write_text(content)
                with self.assertRaises(ValueError):w.clone_config(a,b,'video_threaded','true')
                self.assertFalse(b.exists())
    def test_forbidden(self):
        with self.assertRaises(ValueError):w.clone_config('not_read','not_written','savefile_directory','true')
    def test_trial(self):
        with patch('tcl_gba_workbench.snapshot',side_effect=[snap(100),snap(140)]):
            t=w.Trial(object(),P,'ROM hash','scene','fixed settings','Before','normal')
            r=t.finish('00000010','00000710',30,.5);self.assertEqual(r['advance'],1792);self.assertTrue(t.closed)
            with self.assertRaises(RuntimeError):t.finish('00000010','00000710',30,.5)
    def test_bad_wall(self):
        with patch('tcl_gba_workbench.snapshot',return_value=snap(100)) as probe:
            t=w.Trial(object(),P,'ROM hash','scene','settings','Before','normal')
            with self.assertRaises(ValueError):t.finish('00000010','00000710',3,.5)
            self.assertEqual(probe.call_count,1);self.assertFalse(t.closed)
    def test_build_platform(self):
        with tempfile.TemporaryDirectory() as d,patch('build_windows.sys.platform','linux'):
            p=Path(d)/'new'
            with self.assertRaises(RuntimeError):bw.build(p)
            self.assertFalse(p.exists())
    def test_build_fake(self):
        with tempfile.TemporaryDirectory() as d,patch('build_windows.sys.platform','win32'):
            p=Path(d)/'new'
            def run(cmd,**kw):
                dest=Path(cmd[cmd.index('--distpath')+1]);dest.mkdir();(dest/'Custom-TCL.exe').write_bytes(b'MZ'+b'0'*2048)
            with patch('build_windows.subprocess.run',side_effect=run):exe,sha=bw.build(p)
            self.assertEqual(len(sha),64);self.assertTrue(exe.exists());self.assertIn(sha,(p/'SHA256.txt').read_text())
            with self.assertRaises(FileExistsError):bw.build(p)

    def test_sealed_endpoint(self):
        with patch('tcl_gba_workbench.snapshot',side_effect=[snap(100),snap(140)]) as probe:
            t=w.Trial(object(),P,'ROM hash','scene','settings','Before','normal')
            sealed=t.seal();self.assertIs(sealed.trial,t)
            with self.assertRaises(RuntimeError):t.seal()
            r=t.finish('00000010','00000710',30,.5)
            self.assertEqual(probe.call_count,2);self.assertEqual(r['end']['context']['uptime_seconds'],140)
