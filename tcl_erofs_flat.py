"""Offline, read-only EROFS core inventory and flat-file reader.

Limited to 4 KiB, single-device core layout (no compressed payload decoding).
Reference: https://erofs.docs.kernel.org/en/latest/ondisk/core_ondisk.html
No image mounting, execution, modification or device access.
"""
import argparse
import hashlib
import json
import os
import stat
import struct


class Image:
    def __init__(self, path):
        self.f = open(path, 'rb')
        try:
            self.length = os.fstat(self.f.fileno()).st_size
            if not stat.S_ISREG(os.fstat(self.f.fileno()).st_mode):
                raise ValueError('regular image file required')
            self.limit = self.length
            s = self.read(1024, 128)
            if s[:4] != bytes.fromhex('e2e1f5e0') or s[12] != 12 or s[13] != 0:
                raise ValueError('unsupported superblock')
            if struct.unpack_from('<I', s, 80)[0] & ~1:
                raise ValueError('unsupported incompatibility feature')
            self.bs = 4096
            self.root = struct.unpack_from('<H', s, 14)[0]
            self.meta = struct.unpack_from('<I', s, 40)[0] * self.bs
            self.blocks = struct.unpack_from('<I', s, 36)[0]
            self.limit = self.blocks * self.bs
            if not (4096 <= self.limit <= self.length and self.meta < self.limit):
                raise ValueError('invalid filesystem bounds')
        except Exception:
            self.f.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.f.close()

    def read(self, offset, count):
        if offset < 0 or count < 0 or offset + count > self.limit:
            raise ValueError('read outside filesystem')
        self.f.seek(offset)
        data = self.f.read(count)
        if len(data) != count:
            raise ValueError('short read')
        return data

    def inode(self, nid):
        offset = self.meta + nid * 32
        b = self.read(offset, 32)
        fmt, xattr, mode = struct.unpack_from('<HHH', b)
        if fmt & ~15 or ((fmt >> 1) & 7) > 4:
            raise ValueError('unsupported inode format')
        extended = fmt & 1
        if extended:
            b = self.read(offset, 64)
        size = struct.unpack_from('<Q' if extended else '<I', b, 8)[0]
        block = struct.unpack_from('<I', b, 16)[0]
        return dict(nid=nid, mode=mode, layout=(fmt >> 1) & 7, size=size,
                    block=block, inline=offset+(64 if extended else 32)+(12+4*(xattr-1) if xattr else 0))

    def data(self, i, cap=16*1024*1024):
        s, b, layout = i['size'], i['block'], i['layout']
        if s > cap:
            raise ValueError('file exceeds read cap')
        if not (stat.S_ISREG(i['mode']) or stat.S_ISDIR(i['mode'])):
            raise ValueError('not a regular file or directory')
        if layout == 0:
            return self.read(b*self.bs,s) if s else b''
        if layout == 2:
            full = s//self.bs*self.bs
            tail = s-full
            if tail and i['inline']%self.bs + tail > self.bs:
                raise ValueError('inline tail crosses block')
            return (self.read(b*self.bs,full) if full else b'') + (self.read(i['inline'],tail) if tail else b'')
        raise ValueError('unsupported compressed/chunked payload layout: '+str(layout))

    def directory(self, i):
        d = self.data(i)
        seen = set()
        for pos in range(0,len(d),self.bs):
            b = d[pos:pos+self.bs]
            if len(b) < 12:
                raise ValueError('short directory block')
            off = struct.unpack_from('<H',b,8)[0]
            if off < 12 or off%12 or off >= len(b):
                raise ValueError('invalid directory table')
            for p in range(0,off,12):
                nid,start,_,_ = struct.unpack_from('<QHBB',b,p)
                end = struct.unpack_from('<H',b,p+20)[0] if p+12<off else len(b)
                if not off <= start < end <= len(b):
                    raise ValueError('invalid name bounds')
                raw = b[start:end]
                if p+12==off:
                    raw=raw.rstrip(b'\0')
                name=raw.decode('utf8')
                if not name or '/' in name or '\0' in name or name in seen:
                    raise ValueError('invalid or duplicate name')
                seen.add(name)
                if name not in ('.','..'):
                    yield name,nid

    def inventory(self):
        seen=set(); rows={}; pending=[('',self.root)]
        while pending:
            p,n=pending.pop()
            if len(rows)>=100000 or len(p)>4096 or p in rows:
                raise ValueError('inventory limit or duplicate path')
            i=self.inode(n); rows[p]=i
            if stat.S_ISDIR(i['mode']):
                if n in seen:
                    raise ValueError('directory cycle')
                seen.add(n)
                pending.extend((p+'/'+name,nid) for name,nid in self.directory(i))
        return rows


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('image');p.add_argument('--read',action='append',default=[])
    a=p.parse_args()
    with Image(a.image) as image:
        rows=image.inventory();selected={}
        for name in a.read:
            try:
                if not stat.S_ISREG(rows[name]['mode']):
                    raise ValueError('not regular file')
                b=image.data(rows[name],cap=1024*1024)
                selected[name]={'sha256':hashlib.sha256(b).hexdigest(),'text':b.decode('utf8')}
            except (KeyError,ValueError,UnicodeError) as e:
                selected[name]={'error':str(e)}
        print(json.dumps({'image_bytes':image.length,'filesystem_bytes':image.limit,
                          'inventory':rows,'selected_text':selected},indent=2))


if __name__=='__main__':
    main()
