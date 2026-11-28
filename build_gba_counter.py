"""Reproducible emulator-only synthetic ROM build (Clang/LLD/llvm-objcopy)."""
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import argparse

def build(out):
    src=Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory() as d:
        work=Path(d); elf=work/'counter.elf'; raw=work/'counter.gba'
        flags=['--target=arm-none-eabi','-mcpu=arm7tdmi','-marm','-ffreestanding','-fno-builtin','-fno-unwind-tables','-fno-asynchronous-unwind-tables','-O2']
        subprocess.run([os.environ.get('CLANG','clang'),*flags,'-nostdlib','-fuse-ld=lld','-Wl,-T,'+str(src/'gba_counter.ld'),str(src/'gba_counter_start.S'),str(src/'gba_counter.c'),'-o',str(elf)],check=True)
        subprocess.run([os.environ.get('LLVM_OBJCOPY','llvm-objcopy'),'-O','binary',str(elf),str(raw)],check=True)
        data=bytearray(raw.read_bytes()); data[0xbd]=(-sum(data[0xa0:0xbd])-0x19)&255
        # Header logo intentionally blank; no third-party BIOS/logo distributed.
        if len(data)<=192 or data[4:160]!=bytes(156) or data[0xb2]!=0x96: raise RuntimeError('Unexpected header')
        # Pad to 4 KiB for conservative emulator ROM loading; not a hardware boot ROM.
        if len(data)>4096: raise RuntimeError('Unexpected ROM size')
        data.extend(bytes(4096-len(data)))
        with Path(out).open('xb') as f:f.write(data)
        return hashlib.sha256(data).hexdigest()
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('output');a=p.parse_args();print(build(a.output))
