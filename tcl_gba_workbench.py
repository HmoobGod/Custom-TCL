"""Small read-only GBA capture session and one-variable config experiment export."""
import math
import re
from pathlib import Path
from tcl_gba_bench import snapshot, make_run, hex_advance, rate, compare, token
from tcl_profiles import game_package

# Conservative, intentionally separate experiments. No edits to installed config.
OPTIONS = {'fastforward_frameskip': ('true','false'), 'video_threaded': ('true','false'),
           'rewind_enable': ('true','false'), 'run_ahead_enabled': ('true','false')}

def clone_config(source, destination, key, value):
    if key not in OPTIONS or value not in OPTIONS[key]:
        raise ValueError('Select a supported individual experiment')
    source,destination=Path(source),Path(destination)
    raw=source.read_bytes()
    if len(raw)>2_000_000:raise ValueError('Config too large')
    # Require a single known active definition, with no ambiguity from includes.
    text=raw.decode('utf-8')
    if re.search(r'^\s*#include\b',text,re.M):raise ValueError('Includes require a manual config audit')
    pattern=r'^(\s*'+re.escape(key)+r'\s*=\s*)"(true|false)"([ \t]*(?:#[^\r\n]*)?)(\r?)$'
    matches=list(re.finditer(pattern,text,re.M))
    definitions=re.findall(r'^\s*'+re.escape(key)+r'\s*=',text,re.M)
    if len(matches)!=1 or len(definitions)!=1:raise ValueError('Missing, duplicate or unrecognized setting')
    m=matches[0]
    if m[2]==value:raise ValueError('Setting already has that value')
    changed=text[:m.start(2)]+value+text[m.end(2):]
    with destination.open('xb') as f:f.write(changed.encode('utf-8'))
    return {'setting':key,'original':m[2],'candidate':value,'note':'Private copy only. Original unchanged. Do not overwrite installed configuration; use emulator-supported import/append workflow after reviewing. Restore original configuration when finished.'}

class Trial:
    """Two explicitly separated context snapshots; manual observed wall interval."""
    def __init__(self, adb, package, source, workload, config, profile, mode):
        game_package(package)
        if not all(token(v) for v in (source,workload,config,profile)) or mode not in ('normal','fast_forward'):
            raise ValueError('Enter provenance, workload, settings and profile')
        self.adb=adb; self.fields=(package,'vblank_counter',source,workload,config,profile,mode)
        self.start=snapshot(adb,package)
        self.closed=False
        self.end=None
    def seal(self):
        if self.closed or self.end is not None:raise RuntimeError('Observation already sealed')
        self.end=snapshot(self.adb,self.fields[0])
        return SealedTrial(self)
    def finish(self,start_hex,end_hex,wall,uncertainty):
        if self.closed:raise RuntimeError('Trial already completed')
        advance=hex_advance(start_hex,end_hex)
        if type(wall) not in (int,float) or not math.isfinite(wall) or wall<10 or type(uncertainty) not in (int,float) or not math.isfinite(uncertainty) or not 0<uncertainty<wall:
            raise ValueError('Enter >=10 seconds and positive timing uncertainty below duration')
        end=self.end if self.end is not None else snapshot(self.adb,self.fields[0]);r=make_run(*self.fields,advance,wall,uncertainty,self.start,end)
        self.closed=True;return r

class SealedTrial:
    def __init__(self, trial):self.trial=trial
