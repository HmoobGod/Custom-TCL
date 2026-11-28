"""Data-retaining user-0 removal of explicitly selected factory system apps.
No arbitrary package admission, updated APK removal, data clearing or partition writes.
"""
import argparse
import json
import os
from uuid import uuid4
import re
from pathlib import Path
from tcl_ui import ADB, lock, save
from tcl_system import APPROVED
from tcl_oem import CANDIDATES, preview as oem_preview
from tcl_optimize import archive

RECOMMENDED = tuple(sorted(APPROVED))
ADVANCED = tuple(CANDIDATES)
# Additional discovery only: actual role/owner use and dependency evidence needed.
REVIEW_ONLY = {
    'com.google.android.apps.photos':'Photo viewing/backup; owner use unknown.',
    'com.google.android.googlequicksearchbox':'Search, assistant and launcher integrations.',
    'com.tct.iris':'Manufacturer role unknown.',
    'com.smartmanager.cleanup':'Cleanup/manager role and dependencies unknown.',
    'com.google.android.apps.docs':'Google Drive; preserve if used for project files or offline documents.',
    'com.google.android.feedback':'Feedback mechanism; exact system dependencies unknown.',
    'com.tcl.fmradio':'Radio app; hardware and dependencies not validated.',
}
ALLOWED = frozenset(RECOMMENDED + ADVANCED)
CONFLICTS = ('quick','packages','oem','nps','contain')
FIRMWARE_REFUSAL_PATTERNS = (
    'user version can not delete system package',
    "failure to remove user owner's system package",
)


def is_firmware_removal_refusal(text):
    lower = (text or '').lower()
    return any(pattern in lower for pattern in FIRMWARE_REFUSAL_PATTERNS)


class FirmwareRemovalBlockedError(RuntimeError):
    def __init__(self, package, detail):
        self.package = package
        self.detail = (detail or '').strip()
        super().__init__(
            f'TCL firmware refused user-0 system package removal for {package}: {self.detail}. '
            'Standard ADB frontends invoke the same pm uninstall command. Pre-write journal retained; '
            'run Restore removed to reconcile unchanged state, or run tcl_fw_audit.py (read-only) to locate the firmware gate.'
        )

def select(packages, advanced=False):
    if not isinstance(packages,(list,tuple)) or not packages or any(not isinstance(p,str) or p not in ALLOWED for p in packages) or len(set(packages))!=len(packages):
        raise ValueError('Select distinct eligible packages only')
    if any(p in ADVANCED for p in packages) and (advanced is not True or len(packages)!=1):
        raise ValueError('Advanced OEM removal requires one package and an explicit successful disable-trial attestation')

def inspect(adb,p):
    if p not in ALLOWED: raise ValueError('Package outside removal list')
    # Include packages uninstalled for user 0; require a unique UID across inventory.
    raw=adb.run('shell','pm','list','packages','-u','-U','--user','0')
    rows=[re.fullmatch(r'package:([A-Za-z0-9_.]+)\s+uid:(\d+)',x.strip()) for x in raw.splitlines() if x.strip()]
    if not rows or not all(rows): raise RuntimeError('Package inventory unavailable')
    pairs=[(m[1],int(m[2])) for m in rows]
    uids=[u for k,u in pairs if k==p]
    if len({k for k,u in pairs})!=len(pairs) or len(uids)!=1 or not 10000<=uids[0]<=19999 or sum(u==uids[0] for k,u in pairs)!=1:
        raise RuntimeError('Missing or shared/non-app UID')
    dump=adb.run('shell','dumpsys','package',p)
    # An updated system app may have a second, hidden factory package record.
    # Do not select its factory record or silently uninstall the update.
    if re.search(r'^[ \t]*Hidden system packages:[ \t]*$',dump,re.M) and re.search(r'\bUPDATED_SYSTEM_APP\b',dump):
        raise RuntimeError('Updated system app; preserve')
    if len(re.findall(r'^\s*Package \['+re.escape(p)+r'\]\s*\(',dump,re.M))!=1: raise RuntimeError('Ambiguous package header')
    flags=re.findall(r'^\s*(?:pkgFlags|flags)=\[([^\]\r\n]*)\]\s*$',dump,re.M)
    private=re.findall(r'^\s*(?:privateFlags|privatePkgFlags|pkgPrivateFlags)=\[([^\]\r\n]*)\]\s*$',dump,re.M)
    if not flags or not private or not all('SYSTEM' in x.split() for x in flags): raise RuntimeError('Factory system app not established')
    if re.search(r'\b(?:UPDATED_SYSTEM_APP|PERSISTENT|PRIVILEGED|REQUIRED_FOR_SYSTEM_USER|APEX)\b',dump) or any(x not in ('null','0') for x in re.findall(r'\bsharedUser(?:Id)?\s*=\s*(\S+)',dump)):
        raise RuntimeError('Updated/critical/shared package; preserve')
    paths=re.findall(r'^\s*codePath=(\S+)\s*$',dump,re.M); versions=re.findall(r'^\s*versionCode=(\d+)(?:\s.*)?$',dump,re.M)
    if len(paths)!=1 or len(versions)!=1 or not re.fullmatch(r'/(?:system|system_ext|product|vendor|odm)/(?:app)/[A-Za-z0-9_.+/-]+',paths[0]) or '..' in paths[0].split('/'):
        raise RuntimeError('Recoverable factory app path/version not established')
    user=re.findall(r'^[ \t]*User 0:[ \t]+([^ \t\r\n][^\r\n]*)',dump,re.M)
    if len(user)!=1: raise RuntimeError('Ambiguous primary user state')
    installed=re.findall(r'\binstalled=(true|false)\b',user[0]); enabled=re.findall(r'\benabled=([0-4])\b',user[0])
    if len(installed)!=1 or len(enabled)!=1 or int(enabled[0]) not in (0,1,3): raise RuntimeError('Unexpected user state')
    return {'uid':uids[0],'version':versions[0],'path':paths[0]},installed[0]=='true',int(enabled[0])

def preview(adb,packages,advanced=False):
    select(packages,advanced); device=adb.identity(); rows={}
    if adb.run('shell','settings','get','global','device_provisioned')!='1' or adb.run('shell','settings','get','secure','user_setup_complete')!='1': raise RuntimeError('Setup incomplete')
    policy=adb.run('shell','dumpsys','device_policy')
    if not re.search(r'Device Policy Manager|DevicePolicyManager',policy,re.I) or re.search(r'permission denial|permission denied|error:',policy,re.I): raise RuntimeError('Device policy unknown')
    for p in packages:
        pin,installed,state=inspect(adb,p)
        if not installed: continue
        if p in policy: raise RuntimeError('Package involved in device policy')
        if p in ADVANCED:
            info=oem_preview(adb,p)
            if info['pin']!=pin or info['original']!=state or info['device']!=device: raise RuntimeError('OEM identity mismatch')
        rows[p]={'pin':pin,'original':state}
    if adb.identity()!=device: raise RuntimeError('Device changed')
    return {'device':device,'packages':rows,'note':'User 0 only, keep data/cache; factory APK remains. Advanced trials are not certified safe.'}

def catalog(adb):
    ident=adb.identity(); results={}
    for p in RECOMMENDED+ADVANCED:
        try:
            pin,installed,state=inspect(adb,p)
            results[p]={
                'category':'recommended' if p in RECOMMENDED else 'advanced; explicit unused-app and successful disable trial confirmation required',
                'installed':installed,
                'enabled':state,
                'factory_candidate':True,
                'firmware_removal_note':'User-0 pm uninstall confirmed refused for com.google.android.apps.books on TCL 8188X/8REI (other candidates untested); run Firmware gate audit (read-only) to locate gate scope.',
            }
        except Exception as e: results[p]={'factory_candidate':False,'reason':str(e)}
    raw=adb.run('shell','pm','list','packages','--user','0')
    present=set(re.findall(r'^package:([A-Za-z0-9_.]+)\s*$',raw,re.M))
    for p,reason in REVIEW_ONLY.items():results[p]={'category':'review only','observed_in_inventory':p in present,'reason':reason}
    if adb.identity()!=ident:raise RuntimeError('Device changed')
    return results

def read_journal(adb,journal):
    d=json.loads(journal.read_text(encoding='utf-8'))
    if not isinstance(d,dict) or set(d)!={'schema','device','packages'} or d['schema'] not in ('remove-1','remove-2') or d['device']!=adb.identity() or not isinstance(d['packages'],dict):raise RuntimeError('Invalid journal/device')
    rows=d['packages']
    if d['schema']=='remove-1':select(list(rows),advanced=any(p in ADVANCED for p in rows))
    else:
        if not rows:raise RuntimeError('Empty removal ledger')
        for p in rows:select([p],advanced=p in ADVANCED)
    for row in rows.values():
        if not isinstance(row,dict) or set(row)!={'pin','original'} or type(row['original']) is not int or row['original'] not in (0,1,3):raise RuntimeError('Invalid journal row')
    return d


def extend_journal(journal,data):
    # A crash before replacement leaves the original journal intact; after it,
    # the combined original states are durable before any further device write.
    tmp=journal.with_name(journal.name+'.pending.'+uuid4().hex)
    try:
        save(tmp,data)
        os.replace(tmp,journal)
        if os.name!='nt':
            fd=os.open(str(journal.parent),os.O_RDONLY)
            try:os.fsync(fd)
            finally:os.close(fd)
    finally:
        if tmp.exists():tmp.unlink()


def apply(adb,journal,packages,advanced=False):
    with lock(journal):
        old=read_journal(adb,journal) if journal.exists() else None
        if old:
            # Never stack over a partial failure or an external reinstallation.
            # First restore the original ledger in that case.
            for p,row in old['packages'].items():
                pin,installed,_=inspect(adb,p)
                if installed or pin!=row['pin']:raise RuntimeError('Previous removal incomplete or changed; restore recorded apps first')
        info=preview(adb,packages,advanced); rows=info['packages']; dev=info['device']
        if not rows:return {'changed':False}
        if old:
            if old['device']!=dev or set(rows)&set(old['packages']):raise RuntimeError('Existing removal ledger conflict')
            extend_journal(journal,{'schema':'remove-2','device':dev,'packages':{**old['packages'],**rows}})
        else:save(journal,{'schema':'remove-1','device':dev,'packages':rows})
        if preview(adb,packages,advanced)!=info:raise RuntimeError('Preview changed; journal retained')
        for p,row in rows.items():
            if adb.identity()!=dev or inspect(adb,p)!=(row['pin'],True,row['original']):raise RuntimeError('State changed; journal retained')
            try:
                out=adb.run('shell','pm','uninstall','-k','--user','0','--versionCode',row['pin']['version'],p)
            except Exception as exc:
                detail=str(exc)
                if is_firmware_removal_refusal(detail):
                    raise FirmwareRemovalBlockedError(p, detail) from exc
                raise
            if out!='Success':
                if is_firmware_removal_refusal(out):
                    raise FirmwareRemovalBlockedError(p, out)
                raise RuntimeError(f'Uninstall not confirmed ({out}); journal retained' if out else 'Uninstall not confirmed; journal retained')
            pin,installed,_=inspect(adb,p)
            if adb.identity()!=dev or pin!=row['pin'] or installed:raise RuntimeError('Removal readback failed; journal retained')
        return {'changed':True,'removed':list(rows),'total_recorded':len(rows)+(len(old['packages']) if old else 0),'note':'Removed from user 0, requested data retention; firmware APK remains.'}


def restore(adb,journal):
    with lock(journal):
        d=read_journal(adb,journal);rows=d['packages']
        # Validate all rows before any write. An install-existing may reset enabled state to default.
        for p,row in rows.items():
            if not isinstance(row,dict) or set(row)!={'pin','original'} or type(row['original']) is not int or row['original'] not in (0,1,3):raise RuntimeError('Invalid journal row')
            pin,installed,state=inspect(adb,p)
            if pin!=row['pin'] or (installed and state not in (0,row['original'])):raise RuntimeError('Package identity/state conflict; journal retained')
        for p,row in reversed(list(rows.items())):
            if adb.identity()!=d['device']:raise RuntimeError('Device changed')
            pin,installed,state=inspect(adb,p)
            if pin!=row['pin'] or (installed and state not in (0,row['original'])):raise RuntimeError('Package changed')
            if not installed:
                adb.run('shell','cmd','package','install-existing','--user','0',p)
                pin,installed,state=inspect(adb,p)
                if pin!=row['pin'] or not installed or state not in (0,row['original']):raise RuntimeError('Reinstall readback failed; journal retained')
            if state!=row['original']:
                if adb.identity()!=d['device'] or inspect(adb,p)!=(pin,True,state):raise RuntimeError('State changed')
                adb.run('shell','pm',{0:'default-state',1:'enable',3:'disable-user'}[row['original']],'--user','0',p)
            if adb.identity()!=d['device'] or inspect(adb,p)!=(row['pin'],True,row['original']):raise RuntimeError('Restore readback failed')
        return {'restored':True,'archive':archive(journal)}

def operation(adb,folder,action,packages=(),advanced=False):
    if action not in ('remove','restore'):raise ValueError('Unknown removal operation')
    folder=Path(folder);folder.mkdir(exist_ok=True)
    j=folder/'TCL-remove-restore.json'
    with lock(folder/'TCL-gui-operation.json'):
        if any((folder/('TCL-'+k+'-restore.json')).exists() for k in CONFLICTS):raise RuntimeError('Resolve overlapping optimizer journals first')
        return restore(adb,j) if action=='restore' else apply(adb,j,packages,advanced)

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('action',choices=('catalog','preview','remove','restore'));p.add_argument('--adb',default='adb.exe');p.add_argument('--packages',nargs='+');p.add_argument('--recommended',action='store_true');p.add_argument('--validated-disable-trial',action='store_true');p.add_argument('--confirm',action='store_true');a=p.parse_args()
    if a.action in ('remove','restore') and not a.confirm:p.error('Explicit confirmation required')
    if a.recommended and a.packages:p.error('Choose one selection')
    adb=ADB(a.adb);packages=RECOMMENDED if a.recommended else a.packages or ()
    result=catalog(adb) if a.action=='catalog' else preview(adb,packages,a.validated_disable_trial) if a.action=='preview' else operation(adb,Path.home()/'.custom-tcl',a.action,packages,a.validated_disable_trial)
    print(json.dumps(result,indent=2))
if __name__=='__main__':main()
