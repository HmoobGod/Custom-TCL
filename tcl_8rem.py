"""Scoped 8REM optional-app/animation support and host-only OTA journal migration."""
import hashlib
import json
import os
from pathlib import Path
from uuid import uuid4
from tcl_ui import ADB, FIRMWARE, KEYS, valid, lock
from tcl_ota import ReadOnlyOTA, journal_plan
from tcl_oem import UPDATED_OPTIONAL, parse_ledger, replace_ledger, preview
from tcl_background import TARGETS, OP

EXACT_8REM = 'TCL/8188X2_CA/Venus_WF_NA_OM:14/UP1A.231005.007/8REM:user/release-keys'
EXPECTED = {'ro.build.version.security_patch':'2026-08-05', 'ro.build.version.incremental':'8REM',
            'ro.boot.verifiedbootstate':'green', 'ro.boot.flash.locked':'1',
            'ro.board.platform':'mt6768','ro.soc.model':'MT8786V/N'}


def exact_identity(adb):
    dev = ReadOnlyOTA.identity(adb)
    if dev['firmware'] != EXACT_8REM or not dev['serial']:
        raise RuntimeError('Exact verified 8REM required')
    for k,v in EXPECTED.items():
        if adb.run('shell','getprop',k) != v:
            raise RuntimeError('8REM property mismatch: '+k)
    if ReadOnlyOTA.identity(adb) != dev:
        raise RuntimeError('Device changed during admission')
    return dev


class ExactReadOnly(ReadOnlyOTA):
    def identity(self):
        return exact_identity(self)


class ScopedOTA(ReadOnlyOTA):
    """Only reviewed Google optional, background and UI paths on exact 8REM.

    No general mutation gate change; 8REI GUI paths retain their prior behavior.
    """
    def identity(self):
        dev=ReadOnlyOTA.identity(self)
        dev=dev if dev['firmware']==FIRMWARE else exact_identity(self)
        if getattr(self,'_admitted',dev)!=dev: raise RuntimeError('Device changed after scoped admission')
        self._admitted=dev
        return dev

    def run(self,*args):
        a=tuple(args)
        if len(a)==5 and a[:4]==('shell','settings','get','global') and a[4] in KEYS:
            return ADB.run(self,*a)
        if len(a)==8 and a[:6]==('shell','cmd','appops','get','--user','0') and a[6] in TARGETS and a[7]==OP:
            return ADB.run(self,*a)
        optional_write=(len(a)==6 and a[:2]==('shell','pm') and a[2] in ('default-state','enable','disable-user') and a[3:5]==('--user','0') and a[5] in UPDATED_OPTIONAL)
        bg_write=(len(a)==9 and a[:6]==('shell','cmd','appops','set','--user','0') and a[6] in TARGETS and a[7]==OP and a[8] in ('allow','ignore'))
        ui_write=(len(a)==6 and a[:4]==('shell','settings','put','global') and a[4] in KEYS and valid(a[5]))
        if optional_write or bg_write or ui_write:
            self.identity()
            return ADB.run(self,*a)
        # Only legacy OEM state transitions are needed for Restore all; do not
        # admit any additional commands on 8REM.
        if len(a)==6 and a[:2]==('shell','pm') and a[2] in ('default-state','enable','disable-user') and a[3:5]==('--user','0'):
            from tcl_oem import DISABLE_CANDIDATES
            if a[5] in DISABLE_CANDIDATES and self.identity()['firmware']==FIRMWARE:
                return ADB.run(self,*a)
        return super().run(*a)


def _sync_dir(folder):
    if os.name!='nt':
        fd=os.open(str(folder),os.O_RDONLY)
        try: os.fsync(fd)
        finally: os.close(fd)


def migrate_optional(adb, folder):
    """Host files only. GUI explicit confirmation; no Android writes or restore."""
    if not isinstance(adb, ExactReadOnly):
        raise TypeError('Migration requires exact read-only adapter')
    folder=Path(folder); j=folder/'TCL-oem-restore.json'
    if not folder.is_dir() or not j.is_file() or j.is_symlink():
        raise RuntimeError('Existing local optional journal required')
    with lock(folder/'TCL-gui-operation.json'), lock(j):
        dev=adb.identity()
        old=j.read_bytes(); digest=hashlib.sha256(old).hexdigest()
        data=json.loads(old)
        if data.get('device')==dev:
            ledger=parse_ledger(data,dev)
            for p,row in ledger['packages'].items():
                if p not in UPDATED_OPTIONAL: raise RuntimeError('Unreviewed migration package')
                live=preview(adb,p)
                if live['device']!=dev or live['pin']!=row['pin'] or live['original']!=3:
                    raise RuntimeError('Current journal conflicts with device; preserve')
            if j.read_bytes()!=old or adb.identity()!=dev: raise RuntimeError('Journal/device changed')
            return {'migrated':False,'already_current':True,'packages':list(ledger['packages'])}
        ledger=parse_ledger(data,{**dev,'firmware':FIRMWARE})
        if not set(ledger['packages'])<=UPDATED_OPTIONAL:
            raise RuntimeError('Unreviewed migration package')
        def validate():
            plan=journal_plan(adb,folder)
            if (not plan.get('eligible_for_review') or plan.get('old_ledger_sha256')!=digest or
                plan.get('active_journals')!=[j.name] or j.read_bytes()!=old or adb.identity()!=dev):
                raise RuntimeError('Legacy journal not eligible; preserve')
        validate()
        backup=j.with_name(j.name+'.8REI.'+uuid4().hex+'.bak')
        with backup.open('xb') as f:
            f.write(old);f.flush();os.fsync(f.fileno())
        _sync_dir(folder)
        if backup.read_bytes()!=old: raise RuntimeError('Backup verification failed')
        validate()
        # Preserve schema and every field except exact firmware identity.
        migrated={**data,'device':dev}
        parse_ledger(migrated,dev)
        replace_ledger(j,migrated)
        if json.loads(j.read_bytes())!=migrated or backup.read_bytes()!=old:
            raise RuntimeError('Migration readback failed; preserve original backup')
        return {'migrated':True,'packages':list(ledger['packages']), 'backup':backup.name,
                'old_sha256':digest,'new_sha256':hashlib.sha256(j.read_bytes()).hexdigest(),
                'note':'Host journal migrated; no tablet settings changed.'}
