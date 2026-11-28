"""Read-only 8188X official OTA admission and legacy journal migration preflight.
Never authorizes mutation or rewrites active journals. Exact 8REM fingerprint pending.
"""
import hashlib
import json
import re
from pathlib import Path
from tcl_ui import ADB, MODEL, FIRMWARE
from tcl_oem import DISABLE_CANDIDATES, parse_ledger, preview as optional_preview
from tcl_system import APPROVED, package_state
from tcl_profiles import GAMES, ART_TARGETS, art_plan, game_package
from tcl_mtk_perf import preview_gpu_intervention

PROPS = ('ro.product.model','ro.build.fingerprint','ro.build.version.release',
         'ro.build.version.security_patch','ro.build.version.incremental','ro.build.display.id',
         'ro.boot.verifiedbootstate','ro.boot.flash.locked','ro.board.platform','ro.soc.model',
         'ro.product.device','ro.product.name','ro.product.vendor.device','ro.config.low_ram',
         'ro.lmk.use_psi','ro.lmk.use_minfree_levels','ro.lmk.thrashing_limit',
         'pm.dexopt.bg-dexopt','pm.dexopt.ab-ota')
FAMILY = re.compile(r'TCL/8188X2_CA/Venus_WF_NA_OM:14/[A-Za-z0-9_.-]+/8REM:user/release-keys')
FILES = ('/sys/block/zram0/disksize','/proc/swaps','/proc/pressure/memory')

class ReadOnlyOTA(ADB):
    """Dedicated capability: even accidental use by mutation code cannot write."""
    def run(self,*args):
        a=tuple(args)
        allowed=(a==('devices',) or
            (len(a)==3 and a[:2]==('shell','getprop') and a[2] in PROPS) or
            a in (('shell','am','get-current-user'),('shell','pm','list','users'),
                  ('shell','pm','list','packages','-U','--user','0'),
                  ('shell','device_config','list','game_overlay'),('shell','dumpsys','device_policy'),
                  ('shell','dumpsys','package','dexopt'),('shell','service','list'),('shell','uname','-r')) or
            (len(a)==3 and a[:2]==('shell','cat') and a[2] in FILES) or
            (len(a)==4 and a[:3]==('shell','dumpsys','package') and a[3] in set(APPROVED)|set(DISABLE_CANDIDATES)|set(GAMES)) or
            (len(a)==5 and a[:3]==('shell','cmd','game') and a[3] in ('list-modes','list-configs') and a[4] in GAMES) or
            (len(a)==5 and a[:4]==('shell','device_config','get','game_overlay') and a[4] in GAMES) or
            (len(a)==5 and a[:4]==('shell','dumpsys','activity','services') and a[4] in DISABLE_CANDIDATES) or
            a in (('shell','settings','get','global','device_provisioned'),('shell','settings','get','secure','user_setup_complete'),('shell','settings','get','global','device_demo_mode')))
        if not allowed: raise RuntimeError('OTA review is read-only; command refused')
        return super().run(*args)

    def identity(self):
        if self.run('shell','getprop','ro.product.model')!=MODEL or self.run('shell','getprop','ro.build.version.release')!='14' or self.run('shell','am','get-current-user')!='0':
            raise RuntimeError('Expected 8188X / Android 14 / user 0')
        fp=self.run('shell','getprop','ro.build.fingerprint')
        if fp!=FIRMWARE and not FAMILY.fullmatch(fp):
            raise RuntimeError('Unrecognized firmware lineage: '+fp+'; no changes permitted')
        return {'serial':self.serial,'firmware':fp,'model':MODEL}


def attempt(fn):
    try: return {'ok':True,'result':fn()}
    except Exception as exc: return {'ok':False,'reason':str(exc)}


def journal_plan(adb,folder):
    """Validate old device/pin/state against new live state; never migrate blindly."""
    dev=adb.identity(); folder=Path(folder)
    names=sorted(p.name for p in folder.glob('TCL-*-restore.json'))
    j=folder/'TCL-oem-restore.json'
    if not j.is_file(): return {'active_journals':names,'optional':'not found; preserve original Windows journals'}
    old=j.read_bytes(); digest=hashlib.sha256(old).hexdigest()
    old_dev={**dev,'firmware':FIRMWARE}
    ledger=parse_ledger(json.loads(old),old_dev)
    checks={}
    for p,row in ledger['packages'].items():
        def check():
            live=optional_preview(adb,p)
            if live['device']!=dev or live['pin']!=row['pin'] or live['original']!=3:
                raise RuntimeError('Package pin or disabled state changed; keep original journal')
            return {'disabled':True,'original_enabled_state':row['original'],'pin_matches':True}
        checks[p]=attempt(check)
    if adb.identity()!=dev or j.read_bytes()!=old: raise RuntimeError('Device/journal changed during review')
    return {'active_journals':names,'old_ledger_sha256':digest,'checks':checks,
            'eligible_for_review':bool(checks) and all(v['ok'] for v in checks.values()),
            'note':'Preflight only; no migration, no restore, no automatic ownership transfer. Other journals require schema-specific review.'}


def capture(adb,folder,game,art):
    game_package(game)
    if art not in ART_TARGETS: raise ValueError('Unreviewed ART target')
    dev=adb.identity()
    props={p:attempt(lambda p=p:adb.run('shell','getprop',p)) for p in PROPS}
    if props['ro.build.fingerprint'].get('result')!=dev['firmware']: raise RuntimeError('Firmware changed')
    states={p:attempt(lambda p=p:package_state(adb,p)) for p in sorted(APPROVED)}
    states['com.google.android.apps.photos']=attempt(lambda:optional_preview(adb,'com.google.android.apps.photos')['original'])
    gpu=attempt(lambda:preview_gpu_intervention(adb,game))
    if gpu['ok']:
        # Do not expose serial or active APK path in the shared result.
        gpu['result']={k:v for k,v in gpu['result'].items() if k not in ('device','pin')}
    raw={k:attempt(lambda k=k:adb.run('shell','cmd','game',k,game)) for k in ('list-modes','list-configs')}
    evidence={p:attempt(lambda p=p:adb.run('shell','cat',p)) for p in FILES}
    evidence['kernel']=attempt(lambda:adb.run('shell','uname','-r'))
    evidence['power_services']=attempt(lambda:[s for s in adb.run('shell','service','list').splitlines() if re.search(r'power|thermal|game',s,re.I)])
    result={'firmware':dev['firmware'],'properties':props,'disabled_state_checks':states,
            'legacy_journal_preflight':attempt(lambda:journal_plan(adb,folder)),
            'gpu_preview':gpu,'gpu_raw':raw,'art':attempt(lambda:art_plan(adb,art)),
            'runtime_evidence':evidence,'mutation_allowed':False,
            'note':'Read-only evidence; keep report private. Exact 8REM mutation approval and journal migration pending.'}
    if adb.identity()!=dev: raise RuntimeError('Device changed during capture')
    return result
