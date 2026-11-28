"""Optional-app background restriction; independent of disabled Photos ledger."""
import json
import re
from tcl_ui import lock, save
from tcl_optimize import archive
from tcl_oem import preview as app_preview, identity as app_identity, read_ledger, check_policy

TARGETS = ('com.google.android.apps.docs', 'com.google.android.apps.maps')
OP = 'RUN_ANY_IN_BACKGROUND'


def check(p):
    if p not in TARGETS:
        raise ValueError('Only optional Drive or Maps may be restricted')


def mode(adb, p):
    check(p)
    raw = adb.run('shell', 'cmd', 'appops', 'get', '--user', '0', p, OP).strip()
    # AOSP reports UID overrides alongside package records. Never change one.
    if raw.splitlines() == ['No operations.', 'Default mode: allow']:
        return 'allow'
    m = re.fullmatch(r'RUN_ANY_IN_BACKGROUND: (allow|ignore)(?:; (?:time|rejectTime|duration)=[+0-9a-zA-Z. ]+)*', raw)
    if not m:
        raise RuntimeError('Unknown app-op mode or UID override; no writes')
    return m[1]


def preview(adb, p):
    check(p)
    info = app_preview(adb, p)
    if info['original'] not in (0, 1):
        raise RuntimeError('Already disabled; no additional restriction needed')
    m = mode(adb, p)
    if adb.identity() != info['device'] or app_identity(adb,p) != (info['pin'],info['original']):
        raise RuntimeError('Identity changed')
    return {'device':info['device'], 'package':p, 'pin':info['pin'], 'enabled':info['original'], 'mode':m}


def verify(adb, d, allowed):
    p=d['package']; check(p)
    if adb.identity()!=d['device'] or app_identity(adb,p)!=(d['pin'],d['enabled']):
        raise RuntimeError('Device or package state changed; journal retained')
    m=mode(adb,p)
    if m not in allowed or adb.identity()!=d['device'] or app_identity(adb,p)!=(d['pin'],d['enabled']):
        raise RuntimeError('App-op or package state changed; journal retained')
    return m


def apply(adb, journal, p):
    with lock(journal):
        if journal.exists(): raise RuntimeError('Restore previous background restriction first')
        prior=journal.with_name('TCL-oem-restore.json')
        if prior.exists() and p in read_ledger(adb,prior)['packages']:
            raise RuntimeError('App already belongs to optional-disable ledger')
        d=preview(adb,p)
        if d['mode']=='ignore': return {'changed':False,'package':p}
        save(journal,{'schema':'background-1',**d})
        if preview(adb,p)!=d: raise RuntimeError('Preview changed; journal retained')
        verify(adb,d,('allow',))
        adb.run('shell','cmd','appops','set','--user','0',p,OP,'ignore')
        verify(adb,d,('ignore',))
        return {'changed':True,'package':p,'mode':'ignore','note':'Background restriction, not disablement; no measured savings.'}


def restore(adb,journal):
    with lock(journal):
        d=json.loads(journal.read_text(encoding='utf-8'))
        if not isinstance(d,dict) or set(d)!={'schema','device','package','pin','enabled','mode'} or d['schema']!='background-1' or d['mode']!='allow' or type(d['enabled']) is not int or d['enabled'] not in (0,1):
            raise RuntimeError('Invalid background journal')
        p=d['package']; check(p)
        check_policy(adb.run('shell','dumpsys','device_policy'),p)
        if verify(adb,d,('ignore','allow'))=='ignore':
            verify(adb,d,('ignore',))
            adb.run('shell','cmd','appops','set','--user','0',p,OP,'allow')
        verify(adb,d,('allow',))
        return {'restored':True,'package':p,'archive':archive(journal)}
