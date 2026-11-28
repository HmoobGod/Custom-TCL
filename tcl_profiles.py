"""Explicitly authorized Game Mode candidate and read-only ART/vendor evidence.
Adapted from Gemini R2-next ideas; no imported private telemetry or unsafe paths.
"""
import json
import re
from pathlib import Path
from tcl_ui import lock, save
from tcl_system import OBSERVE, optional
from tcl_gemini_diag import parse_dexopt_dump

GAMES = ('com.fastemulator.gba','com.fastemulator.gbafree','com.explusalpha.GbaEmu','com.retroarch','com.retroarch.aarch64')
MODES = ('standard','performance','battery')
ART_TARGETS = ('com.openai.chatgpt','com.google.android.youtube') + GAMES
BUCKETS = {'5':'exempted','10':'active','20':'working_set','30':'frequent','40':'rare','45':'restricted','50':'never'}

def game_package(package):
    if package not in GAMES: raise ValueError('Select an allowlisted emulator package')
    return package

def game_status(adb, package):
    game_package(package)
    identity=adb.identity()
    raw=adb.run('shell','cmd','game','list-modes',package)
    m=re.fullmatch(re.escape(package)+r' current mode: ([a-z]+), available game modes: \[([a-z, ]+)\]',raw.strip())
    if not m: raise RuntimeError('Game Mode unavailable or unrecognized on this firmware')
    mode=m[1]; supported=tuple(x.strip() for x in m[2].split(','))
    if mode not in MODES or mode not in supported or len(set(supported))!=len(supported): raise RuntimeError('Unknown or unrestorable Game Mode')
    if adb.identity()!=identity: raise RuntimeError('Device changed')
    return {'package':package,'current':mode,'supported':list(supported)}

def apply_game(adb, journal, package, target):
    game_package(package)
    if target not in MODES: raise ValueError('Unsupported target')
    with lock(journal):
        if journal.exists(): raise RuntimeError('Existing journal; restore first')
        ident=adb.identity(); info=game_status(adb,package); orig=info['current']
        if target not in info['supported']: raise RuntimeError('Target mode unsupported')
        if orig==target: return {'changed':False,'current':orig}
        save(journal,{'schema':'game-1','device':ident,'package':package,'original':orig,'target':target})
        if adb.identity()!=ident or game_status(adb,package)!=info: raise RuntimeError('State changed; journal retained')
        adb.run('shell','cmd','game','mode','--user','0',target,package)
        if adb.identity()!=ident or game_status(adb,package)['current']!=target: raise RuntimeError('Readback failed; journal retained')
        return {'changed':True,'package':package,'original':orig,'target':target}

def restore_game(adb,journal):
    with lock(journal):
        d=json.loads(journal.read_text(encoding='utf-8'))
        if not isinstance(d,dict) or set(d)!= {'schema','device','package','original','target'} or d['schema']!='game-1' or d['device']!=adb.identity(): raise RuntimeError('Invalid/mismatched journal')
        p=game_package(d['package']); original,target=d['original'],d['target']
        if original not in MODES or target not in MODES or original==target: raise ValueError('Invalid journal modes')
        archive=journal.with_suffix(journal.suffix+'.restored')
        if archive.exists(): raise RuntimeError('Archive exists; preserve separately')
        info=game_status(adb,p)
        if info['current'] not in (original,target) or original not in info['supported']: raise RuntimeError('External change or original unavailable')
        if info['current']!=original:
            if adb.identity()!=d['device'] or game_status(adb,p)!=info: raise RuntimeError('State changed; journal retained')
            adb.run('shell','cmd','game','mode','--user','0',original,p)
        if adb.identity()!=d['device'] or game_status(adb,p)['current']!=original: raise RuntimeError('Restore failed; journal retained')
        journal.rename(archive)
        return {'restored':True,'package':p,'mode':original}

def art_plan(adb,package):
    if package not in ART_TARGETS: raise ValueError('Select an allowlisted app')
    ident=adb.identity()
    raw=optional(adb,'dumpsys','package','dexopt')
    rows=parse_dexopt_dump(raw or '',[package])
    # All ABI/path records must be recognized and eligible; never recommend unknown/mixed results.
    eligible=bool(rows) and all(r.status in {'verify','quicken','extract','run-from-apk'} for r in rows)
    if adb.identity()!=ident: raise RuntimeError('Device changed')
    return {'package':package,'filters':[r.status for r in rows],'known':bool(rows),'candidate':eligible,
            'suggestion':f'adb shell cmd package compile -m speed-profile {package}' if eligible else None,
            'note':'Plan only; exact prior ART artifacts cannot be restored. Protected apps require explicit authorization.'}

def vendor_runtime(adb,package):
    if package not in OBSERVE: raise ValueError('Select an observation package')
    ident=adb.identity(); raw=optional(adb,'dumpsys','activity','services',package)
    ops=optional(adb,'cmd','appops','get','--user','0',package)
    bucket=optional(adb,'am','get-standby-bucket','--user','0',package)
    if adb.identity()!=ident: raise RuntimeError('Device changed')
    # Presence of a match is evidence; absence is not dependency proof.
    return {'package':package,'services_probe_available':bool(raw) and 'Permission Denial' not in raw,
            'visible_service_records':re.findall(r'ServiceRecord\{[^\s]+\s+u0\s+([^\s}]+)',raw or ''),
            'visible_foreground_markers':(raw or '').count('isForeground=true'),
            'visible_client_packages':sorted(set(re.findall(r'clientPackageName=([a-zA-Z0-9_.]+)',raw or ''))),
            'standby_bucket':BUCKETS.get(bucket,bucket if bucket in BUCKETS.values() else None),
            'appops':{k:m[1] for k in ('RUN_IN_BACKGROUND','RUN_ANY_IN_BACKGROUND','START_FOREGROUND') if (m:=re.search(r'\b'+k+r':\s*([a-zA-Z0-9_]+)',ops or ''))},
            'note':'Partial runtime evidence, not safe-to-disable certification. No standby or package mutation.'}
