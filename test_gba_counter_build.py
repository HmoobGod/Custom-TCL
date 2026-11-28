import shutil
import struct
import tempfile
import unittest
from pathlib import Path
from build_gba_counter import build
class RomBuild(unittest.TestCase):
    @unittest.skipUnless(all(shutil.which(x) for x in ('clang','ld.lld','llvm-objcopy')),'Native ARM build tools unavailable')
    def test_reproducible_header(self):
        with tempfile.TemporaryDirectory() as d:
            a,b=Path(d)/'a.gba',Path(d)/'b.gba'
            self.assertEqual(build(a),build(b));data=a.read_bytes();self.assertEqual(data,b.read_bytes());self.assertEqual(len(data),4096)
            self.assertEqual(struct.unpack_from('<I',data)[0],0xea00002e);self.assertEqual(data[4:160],bytes(156));self.assertEqual(data[0xa0:0xac],b'TCLVBENCH   ');self.assertEqual(data[0xb2],0x96);self.assertEqual((sum(data[0xa0:0xbe])+0x19)&255,0)
            with self.assertRaises(FileExistsError):build(a)
