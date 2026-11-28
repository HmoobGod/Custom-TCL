import struct
import stat
import tempfile
import unittest
from pathlib import Path
from tcl_erofs_flat import Image


def fixture(layout=2):
    b=bytearray(8192)
    struct.pack_into('<I',b,1024,0xe0f5e1e2)
    b[1036]=12
    struct.pack_into('<H',b,1038,40)
    struct.pack_into('<I',b,1060,2)
    # Compact directory, no xattrs, one entry and inline filename.
    struct.pack_into('<HHHHIIIIHHI',b,1280,4,0,stat.S_IFDIR|0o755,2,16,0,0xffffffff,1,0,0,0)
    struct.pack_into('<QHBB',b,1312,44,12,1,0)
    b[1324:1328]=b'test'
    struct.pack_into('<HHHHIIIIHHI',b,1408,layout<<1,0,stat.S_IFREG|0o644,1,4,0,1,2,0,0,0)
    b[1440:1444]=b'data';b[4096:4100]=b'flat'
    return b


class TestCore(unittest.TestCase):
    def run_image(self,b,fn):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'image';p.write_bytes(b)
            with Image(p) as im:fn(im)
            self.assertEqual(p.read_bytes(),b)

    def test_inline(self):
        self.run_image(fixture(),lambda im:self.assertEqual(im.data(im.inventory()['/test']),b'data'))

    def test_flat(self):
        self.run_image(fixture(0),lambda im:self.assertEqual(im.data(im.inventory()['/test']),b'flat'))

    def test_compressed_refusal(self):
        def check(im):
            with self.assertRaisesRegex(ValueError,'unsupported compressed'):im.data(im.inventory()['/test'])
        self.run_image(fixture(3),check)

    def test_directory_cycle(self):
        b=fixture();struct.pack_into('<Q',b,1312,40)
        def check(im):
            with self.assertRaisesRegex(ValueError,'cycle'):im.inventory()
        self.run_image(b,check)

    def test_bad_name_offset(self):
        b=fixture();struct.pack_into('<H',b,1320,11)
        def check(im):
            with self.assertRaisesRegex(ValueError,'directory table'):im.inventory()
        self.run_image(b,check)

    def test_bounds(self):
        b=fixture(0);struct.pack_into('<I',b,1424,2)
        def check(im):
            with self.assertRaisesRegex(ValueError,'outside'):im.data(im.inventory()['/test'])
        self.run_image(b,check)

    def test_bad_magic(self):
        b=fixture();b[1024]=0
        with self.assertRaisesRegex(ValueError,'superblock'):self.run_image(b,lambda im:None)

if __name__=='__main__':unittest.main()
