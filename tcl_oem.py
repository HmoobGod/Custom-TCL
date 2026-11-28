"""Individually authorized, reversible OEM disable experiments; never part of Quick Optimize."""
import json
import os
from uuid import uuid4
import re
from pathlib import Path
from tcl_ui import lock, save
from tcl_optimize import archive

CANDIDATES = {
    'com.tct.retaildemo': 'Retail demo candidate; never disable on demo/provisioning devices.',
    'com.tct.smart.nps': 'Feedback candidate; exact role and dependencies not proven.',
    'com.tct.onetouchbooster': 'Booster candidate; may affect vendor optimization behavior.',
    'com.tct.smart.switchphone': 'Possible device migration app; only if not needed, setup complete and disable/use/restore validated.',
    'com.google.android.apps.maps': 'Google Maps navigation app; only if not needed, alternative navigation confirmed and disable/use/restore validated.',
}

# Disable-only optional apps must never enter the removal allowlist.
DISABLE_ONLY = {
    'com.google.android.apps.docs': 'Google Drive: only if file sync, uploads, offline documents and project file access are not needed on this tablet; verify alternative access and no pending uploads.',
    'com.google.android.apps.photos': 'Google Photos: only if backup, photo viewing and editing are not needed on this tablet; verify alternative gallery and backups first.',
}
DISABLE_CANDIDATES = {**CANDIDATES, **DISABLE_ONLY}
# Updated Maps is eligible for disable checks only; removal keeps its separate factory gate.
UPDATED_OPTIONAL = frozenset(DISABLE_ONLY) | {'com.google.android.apps.maps'}

def check_package(package):
    if package not in DISABLE_CANDIDATES: raise ValueError('Not an individually reviewed OEM candidate')

def identity(adb, package):
    check_package(package)
    raw=adb.run('shell','pm','list','packages','-U','--user','0')
    rows=[re.fullmatch(r'package:([A-Za-z0-9_.]+)\s+uid:(\d+)',line.strip()) for line in raw.splitlines() if line.strip()]
    if not rows or not all(rows): raise RuntimeError('Package UID inventory unavailable')
    pairs=[(m[1],int(m[2])) for m in rows]
    if len({p for p,u in pairs})!=len(pairs): raise RuntimeError('Ambiguous inventory')
    matches=[u for p,u in pairs if p==package]
    if len(matches)!=1 or not 10000<=matches[0]<=19999 or sum(u==matches[0] for p,u in pairs)!=1: raise RuntimeError('Not a unique ordinary app UID')
    dump=adb.run('shell','dumpsys','package',package)
    # An updated app may have a hidden factory record. For the explicitly
    # disable-only app, pin the active record, never the hidden factory APK.
    # Scan ALL records for critical/shared flags before narrowing.
    if re.search(r'\b(?:PERSISTENT|PRIVILEGED|REQUIRED_FOR_SYSTEM_USER|APEX)\b',dump) or any(v not in ('null','0') for v in re.findall(r'\bsharedUser(?:Id)?\s*=\s*(\S+)',dump)):
        raise RuntimeError('Critical or shared package; preserve')
    if package in UPDATED_OPTIONAL:
        sections=re.split(r'^[ \t]*Hidden system packages:[ \t]*$',dump,flags=re.M)
        if len(sections)>2: raise RuntimeError('Ambiguous hidden factory records')
        if len(sections)==2:
            if not re.search(r'\bUPDATED_SYSTEM_APP\b',sections[0]) or len(re.findall(r'^[ \t]*Package \['+re.escape(package)+r'\][ \t]*\(',sections[1],re.M))!=1:
                raise RuntimeError('Unrecognized updated package evidence')
            dump=sections[0]
    if len(re.findall(r'^\s*Package \['+re.escape(package)+r'\]\s*\(',dump,re.M))!=1: raise RuntimeError('Package header unavailable')
    if re.search(r'\b(?:PERSISTENT|PRIVILEGED|REQUIRED_FOR_SYSTEM_USER)\b',dump) or any(v not in ('null','0') for v in re.findall(r'\bsharedUser(?:Id)?\s*=\s*(\S+)',dump)): raise RuntimeError('Critical or shared package; preserve')
    flags=re.findall(r'^\s*(?:pkgFlags|flags)=\[([^\]\r\n]*)\]\s*$',dump,re.M)
    private=re.findall(r'^\s*(?:privateFlags|privatePkgFlags|pkgPrivateFlags)=\[([^\]\r\n]*)\]\s*$',dump,re.M)
    if not flags or not private: raise RuntimeError('Package flag evidence unavailable')
    rows=re.findall(r'^[ \t]*User 0:[ \t]+([^ \t\r\n][^\r\n]*)',dump,re.M)
    if len(rows)!=1 or re.findall(r'\binstalled=(true|false)\b',rows[0])!=['true']: raise RuntimeError('User state unavailable')
    state=re.findall(r'\benabled=([0-4])\b',rows[0])
    if len(state)!=1 or int(state[0]) not in (0,1,3): raise RuntimeError('Unexpected enabled state')
    # Version identity prevents restoring into a replacement package.
    versions=re.findall(r'^\s*versionCode=(\d+)(?:\s.*)?$',dump,re.M)
    paths=re.findall(r'^\s*codePath=(\S+)\s*$',dump,re.M)
    if len(versions)!=1 or len(paths)!=1: raise RuntimeError('Package version/path unavailable')
    if package in UPDATED_OPTIONAL:
        if not re.fullmatch(r'/(?:data/app|product/app|system/app|system_ext/app|vendor/app|odm/app)/[A-Za-z0-9_.+~=/-]+',paths[0]) or '..' in paths[0].split('/'):
            raise RuntimeError('Unrecognized optional app path')
        if not all('SYSTEM' in f.split() for f in flags): raise RuntimeError('Optional factory app not established')
        updated=all('UPDATED_SYSTEM_APP' in f.split() for f in flags)
        if updated != paths[0].startswith('/data/app/') or updated != (len(sections)==2):
            raise RuntimeError('Optional app update identity inconsistent')
        if re.findall(r'\bhidden=(true|false)\b',rows[0])!=['false'] or re.findall(r'\bsuspended=(true|false)\b',rows[0])!=['false']:
            raise RuntimeError('Optional app hidden/suspended state unknown or changed')
    return {'uid':matches[0],'version':versions[0],'path':paths[0]},int(state[0])

def check_policy(policy, package):
    """Narrow compatibility fix for the observed optional Photos trial.

    AOSP PersonalAppsSuspensionHelper dumps *eligible* suspension targets,
    not an active restriction. Do not ignore mentions anywhere else.
    """
    if not re.search(r'Device Policy Manager|DevicePolicyManager',policy,re.I) or re.search(r'permission denial|permission denied|error:',policy,re.I):
        raise RuntimeError('Device policy evidence unavailable')
    if package not in policy:
        return  # Existing conservative package-reference check, unchanged.
    if package not in UPDATED_OPTIONAL:
        raise RuntimeError('Package involved in device policy')
    lines=policy.lstrip('\ufeff').splitlines()
    lines=[line.rstrip() for line in lines if line.strip()]
    def refuse():
        raise RuntimeError('Package involved in device policy or unmanaged state not established')
    if not lines or lines[0]!='Current Device Policy Manager state:': refuse()
    admins=[i for i,line in enumerate(lines) if 'Enabled Device Admins' in line]
    empty_admin=['  Enabled Device Admins (User 0, provisioningState: 0):',
                 '    mPasswordOwner=-1','    mPasswordTokenHandle=0',
                 '    mAppsSuspended=false','    mUserSetupComplete=true',
                 '    mAffiliationIds={}','    mNewUserDisclaimer=null']
    if len(admins)!=1 or lines[admins[0]:admins[0]+len(empty_admin)]!=empty_admin: refuse()
    end=admins[0]+len(empty_admin)
    if end>=len(lines) or not re.fullmatch(r'  [^ ].*:',lines[end]): refuse()
    for label,expected in [('Device Owner Type:', '    Device Owner Type: -1'),('Has PO:', '    Has PO:')]:
        if [line for line in lines if label in line]!=[expected]: refuse()
    if any(re.search(r'\b(?:device owner|profile owner|active admin|enabled device admins)\b',line,re.I)
           and line not in (empty_admin[0],'    Device Owner Type: -1') for line in lines): refuse()
    helpers=[i for i,line in enumerate(lines) if line=='  PersonalAppsSuspensionHelper']
    headers=[i for i,line in enumerate(lines) if 'Packages subject to suspension:' in line]
    if len(helpers)!=1 or len(headers)!=1: refuse()
    start=headers[0]; helper=helpers[0]
    if start<=helper or any(not line.startswith('    ') for line in lines[helper+1:start]): refuse()
    m=re.fullmatch(r'    Packages subject to suspension: ([1-9][0-9]{0,3}) apps?',lines[start])
    if not m: refuse()
    count=int(m[1]); stop=start+1+count
    if stop>=len(lines) or not re.fullmatch(r'  [^ ].*',lines[stop]): refuse()
    packages=[]
    for n,line in enumerate(lines[start+1:stop]):
        match=re.fullmatch(r'      '+str(n)+r': ([A-Za-z0-9_.]+)',line)
        if not match: refuse()
        packages.append(match[1])
    if len(set(packages))!=count or package not in packages: refuse()
    if any(package in line for line in lines[:start]+lines[stop:]): refuse()

def preview(adb,package):
    ident=adb.identity(); pin,state=identity(adb,package)
    if adb.run('shell','settings','get','global','device_provisioned')!='1' or adb.run('shell','settings','get','secure','user_setup_complete')!='1': raise RuntimeError('Device setup not complete')
    if package=='com.tct.retaildemo' and adb.run('shell','settings','get','global','device_demo_mode') not in ('0','null'): raise RuntimeError('Demo device or unknown demo state')
    raw=adb.run('shell','dumpsys','activity','services',package)
    if not re.fullmatch(r'ACTIVITY MANAGER SERVICES \(dumpsys activity services\)\s*\(nothing\)\s*',raw.strip()): raise RuntimeError('Active services or unknown service output')
    policy=adb.run('shell','dumpsys','device_policy')
    check_policy(policy,package)
    if adb.identity()!=ident: raise RuntimeError('Device changed')
    return {'device':ident,'package':package,'pin':pin,'original':state,'warning':DISABLE_CANDIDATES[package]+' Live checks are partial, not proof of safety.'}

def set_state(adb,p,state):
    check_package(p)
    if type(state) is not int or state not in (0,1,3): raise ValueError('Invalid state')
    adb.run('shell','pm',{0:'default-state',1:'enable',3:'disable-user'}[state],'--user','0',p)

def read_ledger(adb,journal):
    return parse_ledger(json.loads(journal.read_text(encoding='utf-8')), adb.identity())

def parse_ledger(d,device):
    if not isinstance(d,dict) or d.get('device')!=device: raise RuntimeError('Invalid journal/device')
    if d.get('schema')=='oem-1' and set(d)=={'schema','device','package','pin','original'}:
        check_package(d['package'])
        rows={d['package']:{'pin':d['pin'],'original':d['original']}}
    elif d.get('schema')=='oem-2' and set(d)=={'schema','device','packages'} and isinstance(d['packages'],dict) and d['packages']:
        rows=d['packages']
    else: raise RuntimeError('Invalid journal')
    for p,row in rows.items():
        check_package(p)
        if not isinstance(row,dict) or set(row)!={'pin','original'} or type(row['original']) is not int or row['original'] not in (0,1): raise RuntimeError('Invalid journal row')
        pin=row['pin']
        if not isinstance(pin,dict) or set(pin)!={'uid','version','path'} or type(pin['uid']) is not int or not 10000<=pin['uid']<=19999 or not isinstance(pin['version'],str) or not re.fullmatch(r'[0-9]+',pin['version']) or not isinstance(pin['path'],str) or not pin['path'].startswith('/'):
            raise RuntimeError('Invalid journal pin')
    return {'schema':'oem-2','device':d['device'],'packages':rows}


def replace_ledger(journal,data):
    # Same-directory durable temporary write, then atomic replacement. Keep
    # original file intact if preparing the replacement fails.
    tmp=journal.with_name(journal.name+'.pending.'+uuid4().hex)
    try:
        save(tmp,data)
        os.replace(tmp,journal)
        if os.name!='nt':
            fd=os.open(str(journal.parent),os.O_RDONLY)
            try: os.fsync(fd)
            finally: os.close(fd)
    finally:
        if tmp.exists(): tmp.unlink()


def verify_rows(adb,dev,rows,allow_original=False):
    for p,row in rows.items():
        if adb.identity()!=dev: raise RuntimeError('Device changed; journal retained')
        pin,state=identity(adb,p)
        if pin!=row['pin'] or state not in ((3,row['original']) if allow_original else (3,)):
            raise RuntimeError('Recorded app changed or previous disable incomplete; journal retained')
    if adb.identity()!=dev: raise RuntimeError('Device changed; journal retained')


def apply(adb,journal,p):
    check_package(p)
    with lock(journal):
        old=read_ledger(adb,journal) if journal.exists() else None
        rows=old['packages'] if old else {}
        if old: verify_rows(adb,old['device'],rows)
        info=preview(adb,p);dev=info['device']
        if old and old['device']!=dev: raise RuntimeError('Device changed; journal retained')
        if info['original']==3:return {'changed':False}
        if p in rows: raise RuntimeError('Existing ledger conflict')
        row={'pin':info['pin'],'original':info['original']}
        if old:
            replace_ledger(journal,{'schema':'oem-2','device':dev,'packages':{**rows,p:row}})
        else:
            # Preserve exact legacy format for a single app.
            save(journal,{'schema':'oem-1','device':dev,'package':p,**row})
        if preview(adb,p)!=info: raise RuntimeError('Package changed; journal retained')
        verify_rows(adb,dev,rows)
        if adb.identity()!=dev or identity(adb,p)!=(row['pin'],row['original']): raise RuntimeError('Package changed; journal retained')
        set_state(adb,p,3)
        verify_rows(adb,dev,{**rows,p:row})
        return {'changed':True,'package':p,'total_recorded':len(rows)+1,'warning':info['warning']}


def restore(adb,journal,package=None):
    with lock(journal):
        d=read_ledger(adb,journal);rows=d['packages'];dev=d['device']
        if package is not None:
            check_package(package)
            if package not in rows: raise RuntimeError('Selected app not recorded in recovery ledger')
        targets=rows if package is None else {package:rows[package]}
        remaining={p:row for p,row in rows.items() if p not in targets}
        # Refuse conflicting state before ANY write; leave other apps disabled.
        verify_rows(adb,dev,targets,allow_original=True)
        verify_rows(adb,dev,remaining)
        for p,row in reversed(list(targets.items())):
            pin,state=identity(adb,p)
            if adb.identity()!=dev or pin!=row['pin'] or state not in (3,row['original']): raise RuntimeError('Package identity/state changed; journal retained')
            if state!=row['original']:
                if adb.identity()!=dev or identity(adb,p)!=(pin,state):raise RuntimeError('Device/package changed')
                set_state(adb,p,row['original'])
            if adb.identity()!=dev or identity(adb,p)!=(pin,row['original']):raise RuntimeError('Restore readback failed')
        verify_rows(adb,dev,remaining)
        for p,row in targets.items():
            if adb.identity()!=dev or identity(adb,p)!=(row['pin'],row['original']): raise RuntimeError('Final restore readback failed')
        if remaining:
            # Save complete previous recovery information before shrinking the active ledger.
            receipt=journal.with_name(journal.name+'.restored.'+uuid4().hex+'.json')
            save(receipt,{'schema':'oem-2','device':dev,'packages':targets})
            replace_ledger(journal,{'schema':'oem-2','device':dev,'packages':remaining})
            return {'restored':True,'package':package,'remaining':len(remaining),'archive':str(receipt)}
        return {'restored':True,'archive':archive(journal)}
