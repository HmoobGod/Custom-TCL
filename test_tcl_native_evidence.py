import unittest,tempfile,pathlib,subprocess,zipfile,json
from tcl_dex_refs import instructions
from tcl_8rem_capture import capture, EXPECTED, PATHS

class TestInstructions(unittest.TestCase):
    def test_operand_not_opcode(self):
        self.assertEqual([o for p,o,w in instructions([0x14,0x6e,0x1a,0x0e])],[0x14,0x0e])
    def test_payload(self):
        self.assertEqual([o for p,o,w in instructions([0x100,1,0,0,0x6e,0,0x0e])],[0,0x0e])
    def test_unknown(self):
        with self.assertRaises(ValueError):list(instructions([0xe3]))
    def test_truncated(self):
        with self.assertRaises(ValueError):list(instructions([0x6e,0]))

class TestCapture(unittest.TestCase):
    def fake(self,wrong=False,second=False):
        calls=[]; counts={}
        def r(a):
            calls.append(a);out='';code=0
            if a[1:] == ['devices']:out='List of devices attached\nTESTSERIAL\tdevice\n'
            elif a[3:5]==['shell','getprop']:
                k=a[5];counts[k]=counts.get(k,0)+1;out=EXPECTED.get(k,'')
                if k=='ro.build.fingerprint' and (wrong or second and counts[k]>1):out='wrong'
            elif a[3:5]==['shell','ls']:out='file.jar\n'
            elif a[3]=='pull':
                if a[4]==PATHS[0]:pathlib.Path(a[5]).write_bytes(b'xml')
                else:code=1
            else:raise AssertionError(a)
            return subprocess.CompletedProcess(a,code,out,'')
        return r,calls
    def test_capture(self):
        with tempfile.TemporaryDirectory() as d:
            p=pathlib.Path(d)/'out.zip';r,c=self.fake();capture('adb',p,r)
            with zipfile.ZipFile(p) as z:
                self.assertEqual(z.testzip(),None);m=z.read('manifest.json');self.assertNotIn(b'TESTSERIAL',m);self.assertEqual(json.loads(m)['files'][PATHS[0]]['status'],'read')
            self.assertEqual(sum(a[3]=='pull' for a in c if len(a)>3),len(PATHS))
    def test_wrong(self):
        with tempfile.TemporaryDirectory() as d:
            p=pathlib.Path(d)/'out.zip';r,c=self.fake(wrong=True)
            with self.assertRaises(RuntimeError):capture('adb',p,r)
            self.assertFalse(p.exists());self.assertFalse(any('pull' in a for a in c))
    def test_changed(self):
        with tempfile.TemporaryDirectory() as d:
            p=pathlib.Path(d)/'out.zip';r,c=self.fake(second=True)
            with self.assertRaises(RuntimeError):capture('adb',p,r)
            self.assertFalse(p.exists())
    def test_no_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            p=pathlib.Path(d)/'out.zip';p.write_bytes(b'old');r,c=self.fake()
            with self.assertRaises(FileExistsError):capture('adb',p,r)
            self.assertEqual(p.read_bytes(),b'old');self.assertEqual(c,[])
