"""Tablet-first quick profile and separately authorized NPS background experiment.
Uses existing R2 state accessors. No package removal, clock writes, or ART mutation.
"""
import argparse
import json
import re
from pathlib import Path
from uuid import uuid4
from tcl_ui import ADB, KEYS, TARGET, valid, preview as ui_preview, lock, save
from tcl_system import APPROVED, package_state, set_state

NPS = 'com.tct.smart.nps'
OP = 'RUN_ANY_IN_BACKGROUND'


def quick_preview(adb):
    ident = adb.identity()
    states = {p: package_state(adb, p) for p in sorted(APPROVED)}
    if any(v not in (0, 1, 3) for v in states.values()):
        raise RuntimeError('Unexpected package state; no changes')
    animations = ui_preview(adb)
    if adb.identity() != ident:
        raise RuntimeError('Device changed')
    return {'device': ident, 'packages': {p:v for p,v in states.items() if v != 3},
            'animations': {k:v for k,v in animations.items() if float(v)>float(TARGET)}}


def nps_probe(adb):
    """Conservative experiment eligibility, NOT proof of dependency safety."""
    ident = adb.identity()
    raw = adb.run('shell','pm','list','packages','-U','--user','0')
    # Require an unambiguous, complete-format UID listing and no shared UID.
    lines = [x.strip() for x in raw.splitlines() if x.strip()]
    matches = [re.fullmatch(r'package:([A-Za-z0-9_.]+)\s+uid:(\d+)',x) for x in lines]
    if not matches or not all(matches): raise RuntimeError('Package UID listing unavailable')
    entries = [(m[1],int(m[2])) for m in matches]
    if len({p for p,u in entries}) != len(entries): raise RuntimeError('Duplicate UID listing')
    uids = [u for p,u in entries if p == NPS]
    if len(uids)!=1 or not 10000 <= uids[0] <= 19999 or sum(u==uids[0] for p,u in entries)!=1:
        raise RuntimeError('NPS absent, non-app UID or shared UID')
    dump = adb.run('shell','dumpsys','package',NPS)
    if not re.search(r'^\s*Package \['+re.escape(NPS)+r'\]\s*\(',dump,re.M): raise RuntimeError('Missing package identity')
    if re.search(r'\b(?:PERSISTENT|PRIVILEGED)\b|\bsharedUser(?:Id)?\s*=',dump): raise RuntimeError('Privileged/persistent/shared package; preserve')
    if package_state(adb,NPS) not in (0,1): raise RuntimeError('NPS not enabled')
    services = adb.run('shell','dumpsys','activity','services',NPS)
    if not re.fullmatch(r'ACTIVITY MANAGER SERVICES \(dumpsys activity services\)\s*\(nothing\)\s*',services.strip()):
        raise RuntimeError('Active services or unknown service output; preserve')
    ops = adb.run('shell','cmd','appops','get','--user','0',NPS,OP)
    # Require explicit package mode and refuse UID-level overrides, no inferred default.
    m = re.fullmatch(r'RUN_ANY_IN_BACKGROUND:\s*(allow|ignore)(?:;[^\r\n]*)?',ops.strip())
    if not m: raise RuntimeError('Explicit package app-op mode unavailable')
    if adb.identity()!=ident: raise RuntimeError('Device changed')
    return {'device':ident,'uid':uids[0],'mode':m[1]}


def nps_mode(adb):
    # Restore does not require idle services (they can legitimately change).
    raw=adb.run('shell','cmd','appops','get','--user','0',NPS,OP)
    m=re.fullmatch(r'RUN_ANY_IN_BACKGROUND:\s*(allow|ignore)(?:;[^\r\n]*)?',raw.strip())
    if not m: raise RuntimeError('Unknown package app-op mode')
    return m[1]


def nps_identity(adb,uid):
    raw=adb.run('shell','pm','list','packages','-U','--user','0')
    rows=[re.fullmatch(r'package:([A-Za-z0-9_.]+)\s+uid:(\d+)',x.strip()) for x in raw.splitlines() if x.strip()]
    if not rows or not all(rows) or [(m[1],int(m[2])) for m in rows if m[1]==NPS or int(m[2])==uid]!=[(NPS,uid)]:
        raise RuntimeError('NPS UID changed or shared; stop')


def apply_nps(adb,journal):
    with lock(journal):
        if journal.exists(): raise RuntimeError('Restore existing NPS experiment first')
        info=nps_probe(adb)
        if info['mode']=='ignore': return {'changed':False}
        save(journal,{'schema':'nps-1','device':info['device'],'uid':info['uid'],'original':'allow'})
        if nps_probe(adb)!=info: raise RuntimeError('NPS changed; journal retained')
        adb.run('shell','cmd','appops','set','--user','0',NPS,OP,'ignore')
        if adb.identity()!=info['device'] or nps_mode(adb)!='ignore': raise RuntimeError('Readback failed; journal retained')
        return {'changed':True,'package':NPS,'mode':'ignore','note':'Experimental background restriction; no package disabled. Test normal functionality.'}


def archive(journal):
    dest=journal.with_name(journal.name+'.restored.'+uuid4().hex)
    journal.rename(dest)
    return dest.name


def restore_nps(adb,journal):
    with lock(journal):
        d=json.loads(journal.read_text(encoding='utf-8'))
        if not isinstance(d,dict) or set(d)!={'schema','device','uid','original'} or d['schema']!='nps-1' or d['device']!=adb.identity() or type(d['uid']) is not int or not 10000<=d['uid']<=19999 or d['original']!='allow': raise RuntimeError('Invalid NPS journal')
        nps_identity(adb,d['uid'])
        if nps_mode(adb)!='allow':
            if adb.identity()!=d['device']: raise RuntimeError('Device changed')
            nps_identity(adb,d['uid'])
            adb.run('shell','cmd','appops','set','--user','0',NPS,OP,'allow')
        if adb.identity()!=d['device'] or nps_mode(adb)!='allow': raise RuntimeError('NPS restore failed')
        return {'restored':True,'archive':archive(journal)}


def apply_quick(adb,journal):
    with lock(journal):
        if journal.exists(): raise RuntimeError('Restore existing quick profile first')
        p=quick_preview(adb)
        if not p['packages'] and not p['animations']: return {'changed':False}
        save(journal,{'schema':'quick-1',**p})
        for k,v in p['packages'].items():
            if adb.identity()!=p['device'] or package_state(adb,k)!=v: raise RuntimeError('State changed; journal retained')
            set_state(adb,k,3)
        for k,v in p['animations'].items():
            if adb.identity()!=p['device'] or adb.get(k)!=v: raise RuntimeError('State changed; journal retained')
            adb.put(k,TARGET)
        if adb.identity()!=p['device'] or any(package_state(adb,k)!=3 for k in p['packages']) or any(float(adb.get(k))!=float(TARGET) for k in p['animations']): raise RuntimeError('Final readback failed; journal retained')
        return {'changed':True,'packages_disabled':list(p['packages']),'animations_changed':list(p['animations'])}


def restore_quick(adb,journal):
    with lock(journal):
        d=json.loads(journal.read_text(encoding='utf-8'))
        if not isinstance(d,dict) or set(d)!={'schema','device','packages','animations'} or d['schema']!='quick-1' or d['device']!=adb.identity(): raise RuntimeError('Invalid quick journal/device')
        ps,ui=d['packages'],d['animations']
        if not isinstance(ps,dict) or not isinstance(ui,dict) or not(ps or ui) or any(k not in APPROVED or type(v) is not int or v not in (0,1) for k,v in ps.items()) or any(k not in KEYS or not valid(v) or float(v)<=float(TARGET) for k,v in ui.items()): raise RuntimeError('Invalid journal values')
        if any(package_state(adb,k) not in (v,3) for k,v in ps.items()) or any(float(adb.get(k)) not in (float(v),float(TARGET)) for k,v in ui.items()): raise RuntimeError('External change; no restore writes')
        for k,v in reversed(list(ui.items())):
            if adb.identity()!=d['device']: raise RuntimeError('Device changed')
            now=float(adb.get(k))
            if now==float(v): continue
            if now!=float(TARGET): raise RuntimeError('External change; journal retained')
            adb.put(k,v)
        for k,v in reversed(list(ps.items())):
            if adb.identity()!=d['device']: raise RuntimeError('Device changed')
            now=package_state(adb,k)
            if now==v: continue
            if now!=3: raise RuntimeError('External change; journal retained')
            set_state(adb,k,v)
        if adb.identity()!=d['device'] or any(package_state(adb,k)!=v for k,v in ps.items()) or any(float(adb.get(k))!=float(v) for k,v in ui.items()): raise RuntimeError('Restore verification failed')
        return {'restored':True,'archive':archive(journal)}


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('mode',choices=['preview','quick','undo','nps-preview','nps-restrict','nps-restore']);p.add_argument('--adb',default='adb.exe');p.add_argument('--confirm',action='store_true');a=p.parse_args()
    if a.mode not in ('preview','nps-preview') and not a.confirm:p.error('Explicit confirmation required')
    adb=ADB(a.adb)
    if a.mode in ('preview','nps-preview'):
        print(json.dumps((quick_preview if a.mode=='preview' else nps_probe)(adb),indent=2));return
    folder=Path.home()/'.custom-tcl';folder.mkdir(exist_ok=True)
    funcs={'quick':apply_quick,'undo':restore_quick,'nps-restrict':apply_nps,'nps-restore':restore_nps}
    with lock(folder/'TCL-gui-operation.json'):
        if (folder/'TCL-remove-restore.json').exists():raise RuntimeError('Restore removal batch first')
        if (folder/'TCL-contain-restore.json').exists():raise RuntimeError('Restore containment batch first')
        if a.mode=='nps-restrict' and (folder/'TCL-oem-restore.json').exists():raise RuntimeError('Restore OEM trial first')
        if a.mode in ('quick','undo') and any((folder/('TCL-'+k+'-restore.json')).exists() for k in ('ui','packages')): raise RuntimeError('Restore separate GUI profiles first')
        print(json.dumps(funcs[a.mode](adb,folder/('TCL-nps-restore.json' if a.mode.startswith('nps') else 'TCL-quick-restore.json')),indent=2))
if __name__=='__main__':main()
