"""Build the standalone workbench with an already-installed PyInstaller on Windows."""
import argparse
import hashlib
import os
import subprocess
import sys
from pathlib import Path

def build(output, source=None):
    if sys.platform!='win32':raise RuntimeError('Build Windows EXE on Windows, not Linux')
    source=Path(source or Path(__file__).resolve().parent).resolve()
    output=Path(output).resolve()
    # Fresh build directory; never overwrite existing source or artifacts.
    output.mkdir(parents=True,exist_ok=False)
    cmd=[sys.executable,'-m','PyInstaller','--onefile','--windowed','--noupx','--name','Custom-TCL', '--distpath',str(output/'dist'),'--workpath',str(output/'work'),'--specpath',str(output),str(source/'tcl_gui.py')]
    subprocess.run(cmd,cwd=source,check=True)
    exe=output/'dist'/'Custom-TCL.exe'
    if not exe.is_file() or exe.stat().st_size<1024:raise RuntimeError('Missing executable')
    with exe.open('rb') as f:
        if f.read(2)!=b'MZ':raise RuntimeError('Not a Windows executable')
    sha=hashlib.sha256(exe.read_bytes()).hexdigest()
    (output/'SHA256.txt').write_text(sha+'  Custom-TCL.exe\n',encoding='ascii')
    return exe,sha
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('output');a=p.parse_args();print(*build(a.output))
