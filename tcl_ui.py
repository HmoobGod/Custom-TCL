"""TCL 8188X: opt-in animation profile, independent of v0.1 package journal."""
import argparse
import json
import os
import re
import subprocess
from pathlib import Path
from contextlib import contextmanager

MODEL = '8188X'
FIRMWARE = 'TCL/8188X2_CA/Venus_WF_NA_OM:14/UP1A.231005.007/8REI:user/release-keys'
KEYS = ('window_animation_scale', 'transition_animation_scale', 'animator_duration_scale')
TARGET = '0.5'
TARGETS = (TARGET, '0')

def valid(value):
    return isinstance(value, str) and re.fullmatch(r'(?:[0-9]{1,2})(?:\.[0-9]{1,6})?', value) is not None

class ADBCommandError(RuntimeError):
    def __init__(self, command, returncode, stdout='', stderr=''):
        self.command = tuple(command)
        self.returncode = returncode
        self.stdout = (stdout or '').strip()
        self.stderr = (stderr or '').strip()
        detail = ' | '.join(part for part in (self.stdout, self.stderr) if part)
        message = f'ADB command failed (exit {returncode}): {detail}' if detail else f'ADB command failed (exit {returncode})'
        super().__init__(message)

class ADB:
    def __init__(self, path):
        self.path = str(Path(path).resolve())
        self.serial = None
        rows = self.run('devices').splitlines()
        devices = [row.split()[0] for row in rows if re.fullmatch(r'\S+\s+device\s*', row)]
        if len(devices) != 1:
            raise RuntimeError('Connect exactly one authorized tablet')
        self.serial = devices[0]
        self.identity()

    def run(self, *args):
        command = [self.path] + (['-s', self.serial] if self.serial else []) + list(args)
        proc = subprocess.run(command, check=False, capture_output=True, text=True, timeout=20)
        if proc.returncode != 0:
            raise ADBCommandError(command, proc.returncode, proc.stdout, proc.stderr)
        return proc.stdout.strip()

    def identity(self):
        if self.run('shell','getprop','ro.product.model') != MODEL or self.run('shell','getprop','ro.build.fingerprint') != FIRMWARE or self.run('shell','am','get-current-user') != '0':
            raise RuntimeError('Unreviewed device, firmware or Android user; no mutation permitted')
        return {'serial':self.serial,'firmware':FIRMWARE,'model':MODEL}

    def get(self, key):
        if key not in KEYS: raise ValueError('Invalid key')
        value = self.run('shell','settings','get','global',key)
        if not valid(value): raise RuntimeError('Absent or unexpected animation value: '+key)
        return value

    def put(self,key,value):
        if key not in KEYS or not valid(value): raise ValueError('Invalid setting')
        self.run('shell','settings','put','global',key,value)
        if float(self.get(key)) != float(value): raise RuntimeError('Readback failed: '+key)

@contextmanager
def lock(journal):
    path = journal.with_suffix(journal.suffix+'.lock')
    path.mkdir()  # fail closed on concurrent or interrupted use
    try: yield
    finally: path.rmdir()

def save(journal,data):
    with journal.open('x', encoding='utf-8') as f:
        json.dump(data,f,indent=2)
        f.flush(); os.fsync(f.fileno())

def preview(adb):
    adb.identity()
    return {key:adb.get(key) for key in KEYS}

def apply(adb,journal,target=TARGET):
    if target not in TARGETS: raise ValueError('Unsupported animation target')
    with lock(journal):
        if journal.exists(): raise RuntimeError('Existing journal; restore first')
        ident = adb.identity()
        original = preview(adb)
        if adb.identity()!=ident: raise RuntimeError('Device changed')
        changes = {k:v for k,v in original.items() if float(v)>float(target)}
        if not changes: return {}
        # Old readers reject schema 2 rather than applying a wrong rollback.
        save(journal,{'schema':1 if target==TARGET else 2,'device':ident,'original':changes,'target':target})
        if adb.identity()!=ident or preview(adb)!=original: raise RuntimeError('Preview changed; journal retained')
        for key,value in changes.items():
            if adb.identity()!=ident or adb.get(key)!=value: raise RuntimeError('External change; journal retained')
            adb.put(key,target)
        if adb.identity()!=ident or any(float(adb.get(k))!=float(target) for k in changes):
            raise RuntimeError('Final readback failed; journal retained')
        return changes

def restore(adb,journal):
    with lock(journal):
        data=json.loads(journal.read_text(encoding='utf-8'))
        if (not isinstance(data,dict) or set(data)!= {'schema','device','original','target'}
                or type(data['schema']) is not int or (data['schema'],data['target']) not in ((1,TARGET),(2,'0'))
                or data['device']!=adb.identity()):
            raise RuntimeError('Invalid or mismatched journal')
        target=data['target']; ident=data['device']; original=data['original']
        if not isinstance(original,dict) or not original or any(k not in KEYS or not valid(v) or float(v)<=float(target) for k,v in original.items()):
            raise RuntimeError('Invalid original settings')
        current={k:adb.get(k) for k in original}
        if adb.identity()!=ident or any(float(current[k]) not in (float(v),float(target)) for k,v in original.items()):
            raise RuntimeError('External change; journal retained')
        archive=journal.with_suffix(journal.suffix+'.restored')
        if archive.exists(): raise RuntimeError('Archive exists; preserve it separately first')
        for key,value in original.items():
            if adb.identity()!=ident: raise RuntimeError('Device changed; journal retained')
            now=adb.get(key)
            if float(now)==float(value): continue
            if float(now)!=float(target): raise RuntimeError('External change; journal retained')
            adb.put(key,value)
        if adb.identity()!=ident or any(float(adb.get(k))!=float(v) for k,v in original.items()): raise RuntimeError('Restore verification failed')
        journal.rename(archive)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',choices=['preview','apply','restore'],nargs='?',default='preview')
    parser.add_argument('--adb',default='adb.exe' if os.name=='nt' else 'adb')
    parser.add_argument('--journal',type=Path,default=Path('TCL-ui-restore.json'))
    parser.add_argument('--target',choices=TARGETS,default=TARGET,help='Apply only: 0.5x or off')
    parser.add_argument('--confirm',action='store_true',help='Explicitly authorize apply/restore')
    args=parser.parse_args()
    if args.mode!='preview' and not args.confirm: parser.error('Mutation requires --confirm')
    adb=ADB(args.adb)
    if args.mode=='preview': print(json.dumps(preview(adb),indent=2))
    elif args.mode=='apply': print('Changed keys:',list(apply(adb,args.journal,args.target)))
    else: restore(adb,args.journal); print('Original settings verified')

if __name__=='__main__': main()
