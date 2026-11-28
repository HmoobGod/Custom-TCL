"""Read the compact single-block LZ4 layout observed in CKAD EROFS images.
Not a general EROFS extractor. No mount, device access or image changes.
Format reference: https://erofs.docs.kernel.org/en/latest/ondisk/core_ondisk.html
"""
import ctypes
import ctypes.util
import stat
import struct
from tcl_erofs_flat import Image


def lz4_block(raw, size):
    # EROFS zero-padding feature: compressed bytes follow leading zero padding.
    src = raw.lstrip(b'\0')
    if not src or not 0 < size <= 16*1024*1024:
        raise ValueError('invalid LZ4 extent')
    lib = ctypes.CDLL(ctypes.util.find_library('lz4') or 'liblz4.so.1')
    dec = lib.LZ4_decompress_safe
    dec.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
    dec.restype = ctypes.c_int
    dst = ctypes.create_string_buffer(size)
    n = dec(src, dst, len(src), size)
    if n != size:
        raise ValueError('LZ4 extent length mismatch')
    return dst.raw


class CompactImage(Image):
    def data(self, i, cap=16*1024*1024):
        if i['layout'] != 3:
            return super().data(i, cap)
        size = i['size']
        if not stat.S_ISREG(i['mode']) or not 0 < size <= min(cap, 64*1024*1024):
            raise ValueError('unsupported compressed file size/type')
        if struct.unpack_from('<I', self.read(1024,128), 80)[0] != 1:
            raise ValueError('zero padding feature required')
        hdr = (i['inline']+7)//8*8
        if self.read(hdr,8) != bytes.fromhex('0000000001000000'):
            raise ValueError('unsupported compression header')
        start = hdr+8
        count = (size+4095)//4096
        initial = min(count, ((-start)%32)//4)
        middle = ((count-initial)//16)*16
        heads = []
        for lcn in range(count):
            if lcn < initial:
                pos, width = start+lcn*4, 4
            elif lcn < initial+middle:
                pos, width = start+initial*4+(lcn-initial)*2, 2
            else:
                pos, width = start+initial*4+middle*2+(lcn-initial-middle)*4, 4
            span = 8 if width==4 else 32
            slots = span//width
            base = pos//span*span
            slot = (pos-base)//width
            pack = self.read(base,span)
            entries = int.from_bytes(pack[:-4],'little')
            bits = (span-4)*8//slots
            def entry(j):
                v = (entries>>(bits*j))&((1<<bits)-1)
                return v&4095, (v>>12)&3
            off, kind = entry(slot)
            if kind == 2:
                if not heads or off == 0 or off & 2048:
                    raise ValueError('unsupported nonhead')
                continue
            if kind not in (0,1):
                raise ValueError('unsupported cluster kind')
            # Single physical block per extent. Count preceding extent starts
            # in the same pack, skipping nonhead lookback distances.
            delta = 1
            j = slot-1
            while j>=0:
                lo, k = entry(j)
                if k==2:
                    if lo==0 or lo&2048:
                        raise ValueError('invalid lookback')
                    j-=lo
                if j>=0: delta+=1
                j-=1
            phys = int.from_bytes(pack[-4:],'little')+delta
            logical = lcn*4096+off
            if logical==size and lcn==count-1 and kind==0:
                continue  # terminal EOF marker, no data
            if not 0 <= logical < size or (heads and logical<=heads[-1][0]):
                raise ValueError('bad extent boundary')
            if not 0 < phys < self.blocks:
                raise ValueError('bad physical block')
            heads.append((logical,phys,kind))
        if not heads or heads[0][0]!=0 or len(heads)!=i['block']:
            raise ValueError('extent count mismatch')
        result = bytearray()
        for idx,(logical,phys,kind) in enumerate(heads):
            n = (heads[idx+1][0] if idx+1<len(heads) else size)-logical
            raw = self.read(phys*4096,4096)
            if kind==0:
                if n>4096: raise ValueError('unsupported plain extent')
                result.extend(raw[:n])
            else:
                result.extend(lz4_block(raw,n))
        if len(result)!=size: raise ValueError('file size mismatch')
        return bytes(result)
