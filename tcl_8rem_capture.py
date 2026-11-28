"""Collect only selected public system firmware files from the exact 8REM tablet.
No root, remount, service calls, writes to device, app data or serial in report.
Output remains private; missing/denied files are reported rather than bypassed.
"""
import argparse, hashlib, json, pathlib, subprocess, tempfile, zipfile

EXPECTED={'ro.build.fingerprint':'TCL/8188X2_CA/Venus_WF_NA_OM:14/UP1A.231005.007/8REM:user/release-keys','ro.product.model':'8188X','ro.build.version.security_patch':'2026-08-05','ro.boot.verifiedbootstate':'green','ro.boot.flash.locked':'1'}
PROPS=('ro.vendor.app_resolution_tuner','persist.vendor.dbg.disable.art','ro.vendor.game_aisr_enable')
PATHS=tuple('/vendor/etc/'+n for n in ('tct_power_app_cfg.xml','tct_powerscntbl.xml','power_app_cfg.xml','powerscntbl.xml','powercontable.xml','resolution_tuner_app_list.xml','aivrs.ini','gaisr.ini'))+('/system/etc/resolution_tuner_app_list.xml','/system/framework/services.jar','/system/framework/framework.jar','/system_ext/framework/mediatek-services.jar','/system_ext/framework/mediatek-framework.jar','/vendor/lib64/libpowerhal.so','/vendor/lib64/libged.so')

def run(args):
    return subprocess.run(args,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=90,check=False)

def require(result):
    if result.returncode!=0: raise RuntimeError('ADB query failed')
    return result.stdout.strip()

def capture(adb,output,runner=run):
    output=pathlib.Path(output)
    if output.exists(): raise FileExistsError(output)
    rows=require(runner([adb,'devices'])).splitlines()
    if len(rows)!=2 or rows[0]!='List of devices attached' or len(rows[1].split())!=2 or rows[1].split()[1]!='device': raise RuntimeError('Exactly one authorized ADB device required')
    serial=rows[1].split()[0]; prefix=[adb,'-s',serial]
    def prop(k): return require(runner(prefix+['shell','getprop',k]))
    def identity():
        if {k:prop(k) for k in EXPECTED}!=EXPECTED: raise RuntimeError('Firmware identity mismatch')
    identity()
    report={'identity':EXPECTED,'properties':{k:prop(k) for k in PROPS},'files':{},'framework_names':{}}
    # List only names in system framework directories, not personal files.
    for p in ('/system/framework','/system_ext/framework','/product/framework'):
        r=runner(prefix+['shell','ls','-1',p]); report['framework_names'][p]=r.stdout.splitlines() if r.returncode==0 else None
    with tempfile.TemporaryDirectory() as tmp:
        t=pathlib.Path(tmp)
        for n,p in enumerate(PATHS):
            dest=t/str(n)
            r=runner(prefix+['pull',p,str(dest)])
            if r.returncode!=0 or not dest.is_file():
                report['files'][p]={'status':'unavailable'};continue
            if dest.stat().st_size>128*1024*1024: raise RuntimeError('Unexpected firmware file size')
            h=hashlib.sha256()
            with dest.open('rb') as f:
                for block in iter(lambda:f.read(1024*1024),b''): h.update(block)
            h=h.hexdigest()
            report['files'][p]={'status':'read','size':dest.stat().st_size,'sha256':h}
        identity()
        with zipfile.ZipFile(output,'x',compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr('manifest.json',json.dumps(report,indent=2))
            for n,p in enumerate(PATHS):
                if report['files'][p]['status']=='read': z.write(t/str(n),'firmware'+p)
    return report

if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__);a.add_argument('--adb',default='adb');a.add_argument('--out',default='8REM-framework-evidence.zip');args=a.parse_args();r=capture(args.adb,args.out);print('Saved',args.out, sum(x['status']=='read' for x in r['files'].values()),'files; keep private.')
