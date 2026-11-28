import ctypes, ctypes.util, struct, stat, tempfile, unittest
from pathlib import Path
from tcl_erofs_lz4 import CompactImage, lz4_block
from test_tcl_erofs_flat import fixture


def encoded(raw):
    lib=ctypes.CDLL(ctypes.util.find_library('lz4') or 'liblz4.so.1')
    f=lib.LZ4_compress_default
    f.argtypes=[ctypes.c_void_p,ctypes.c_void_p,ctypes.c_int,ctypes.c_int]
    f.restype=ctypes.c_int
    out=ctypes.create_string_buffer(4096)
    n=f(raw,out,len(raw),4096)
    assert 0<n<4096
    return out.raw[:n].rjust(4096,b'\0')


def compressed_fixture():
    raw=b'ABCD'*2200
    b=fixture(3); b.extend(bytes(4096))
    struct.pack_into('<I',b,1060,3)
    struct.pack_into('<I',b,1104,1)
    struct.pack_into('<I',b,1416,len(raw))
    b[1440:1448]=bytes.fromhex('0000000001000000')
    # 3 logical clusters: head, continuation, EOF sentinel; physical block 1.
    b[1448:1464]=struct.pack('<HHIHHI',0x1000,0x2001,0,len(raw)%4096,0,1)
    b[4096:8192]=encoded(raw)
    return b,raw

class TestCompact(unittest.TestCase):
    def check_image(self,b,fn):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'image';p.write_bytes(b)
            with CompactImage(p) as im:fn(im,im.inventory()['/test'])
            self.assertEqual(p.read_bytes(),b)
    def test_extent(self):
        b,r=compressed_fixture(); self.check_image(b,lambda im,i:self.assertEqual(im.data(i),r))
    def test_padding(self):
        raw=b'hello'*200; self.assertEqual(lz4_block(encoded(raw),len(raw)),raw)
    def test_wrong_length(self):
        with self.assertRaisesRegex(ValueError,'length mismatch'):lz4_block(encoded(b'x'*100),99)
    def test_header(self):
        b,r=compressed_fixture();b[1444]=3
        def f(im,i):
            with self.assertRaisesRegex(ValueError,'header'):im.data(i)
        self.check_image(b,f)
    def test_count(self):
        b,r=compressed_fixture();struct.pack_into('<I',b,1424,2)
        def f(im,i):
            with self.assertRaisesRegex(ValueError,'count mismatch'):im.data(i)
        self.check_image(b,f)
    def test_cap(self):
        b,r=compressed_fixture()
        def f(im,i):
            with self.assertRaisesRegex(ValueError,'size/type'):im.data(i,cap=100)
        self.check_image(b,f)
    def test_bad_physical(self):
        b,r=compressed_fixture();struct.pack_into('<I',b,1452,5)
        def f(im,i):
            with self.assertRaisesRegex(ValueError,'physical block'):im.data(i)
        self.check_image(b,f)
if __name__=='__main__':unittest.main()
