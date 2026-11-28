"""Individually authorized, reversible OEM disable experiments; never part of Quick Optimize."""
import json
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
    'com.google.android.apps.photos': 'Google Photos: only if backup, photo viewing and editing are not needed on this tablet; verify alternative gallery and backups first.',
}
DISABLE_CANDIDATES = {**CANDIDATES, **DISABLE_ONLY}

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
    if package in DISABLE_ONLY:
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
    if package in DISABLE_ONLY:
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
    if package not in DISABLE_ONLY:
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

def apply(adb,journal,p):
    with lock(journal):
        if journal.exists(): raise RuntimeError('Restore prior OEM trial first')
        info=preview(adb,p)
        if info['original']==3:return {'changed':False}
        data={k:v for k,v in info.items() if k!='warning'}
        save(journal,{'schema':'oem-1',**data})
        if preview(adb,p)!=info: raise RuntimeError('Package changed; journal retained')
        set_state(adb,p,3)
        if adb.identity()!=info['device'] or identity(adb,p)!=(info['pin'],3): raise RuntimeError('Readback failed; journal retained')
        return {'changed':True,'package':p,'warning':info['warning']}

def restore(adb,journal):
    with lock(journal):
        d=json.loads(journal.read_text(encoding='utf-8'))
        if not isinstance(d,dict) or set(d)!={'schema','device','package','pin','original'} or d['schema']!='oem-1' or d['device']!=adb.identity() or type(d['original']) is not int or d['original'] not in (0,1): raise RuntimeError('Invalid journal')
        p=d['package']; check_package(p); pin,state=identity(adb,p)
        if pin!=d['pin'] or state not in (3,d['original']):raise RuntimeError('Package identity/state changed; journal retained')
        if state!=d['original']:
            if adb.identity()!=d['device'] or identity(adb,p)!=(pin,state):raise RuntimeError('Device/package changed')
            set_state(adb,p,d['original'])
        if adb.identity()!=d['device'] or identity(adb,p)!=(pin,d['original']):raise RuntimeError('Restore readback failed')
        return {'restored':True,'archive':archive(journal)}
