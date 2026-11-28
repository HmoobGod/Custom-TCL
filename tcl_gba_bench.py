"""Read-only GBA throughput experiments. Never infer core throughput from display FPS."""
import argparse
import json
import math
import re
import statistics
from pathlib import Path
from tcl_ui import ADB
from tcl_profiles import game_package
from tcl_system import optional
from tcl_benchmark import context, save_report

GBA_HZ = 16777216 / 280896
KINDS = ('game_clock_seconds', 'verified_core_frames', 'vblank_counter')
MODES = ('normal', 'fast_forward')

def positive(x):
    return type(x) in (int,float) and math.isfinite(x) and x > 0

def token(s):
    return isinstance(s,str) and 0 < len(s.strip()) <= 200

def snapshot(adb, package):
    game_package(package)
    ident = adb.identity()
    ctx = context(adb)
    raw = optional(adb,'dumpsys','battery') or ''
    temps = re.findall(r'^\s*temperature:\s*(-?\d+)\s*$',raw,re.M)
    therm = optional(adb,'dumpsys','thermalservice') or ''
    status = re.findall(r'^\s*Thermal Status:\s*([0-6])\s*$',therm,re.M)
    pid = optional(adb,'pidof',package)
    uptime = optional(adb,'cat','/proc/uptime')
    ctx.update(temperature_c=int(temps[0])/10 if len(temps)==1 else None,
               thermal_status=int(status[0]) if len(status)==1 else None,
               pid=pid if pid and re.fullmatch(r'[1-9]\d*',pid) else None,
               uptime_seconds=float(uptime.split()[0]) if uptime and re.fullmatch(r'\d+(?:\.\d+)?\s+\d+(?:\.\d+)?',uptime) else None)
    policies = {}
    for name in sorted(set((optional(adb,'ls','/sys/devices/system/cpu/cpufreq') or '').split())):
        if not re.fullmatch(r'policy\d{1,3}',name): continue
        base='/sys/devices/system/cpu/cpufreq/'+name+'/'
        policies[name]={k:optional(adb,'cat',base+k) for k in ('scaling_cur_freq','scaling_max_freq','scaling_governor')}
    ctx['cpu_policies']=policies
    nodes={}
    for name in sorted(set((optional(adb,'ls','/sys/class/devfreq') or '').split())):
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}',name) or '..' in name: continue
        nodes[name]={'reported_cur_freq':optional(adb,'cat','/sys/class/devfreq/'+name+'/cur_freq'),'hint':'possible_gpu' if re.search('mali|gpu',name,re.I) else 'unclassified'}
    ctx['devfreq']=nodes
    if adb.identity()!=ident: raise RuntimeError('Device changed')
    return {'identity':ident,'context':ctx}

def make_run(package,kind,source,workload,config,profile,mode,advance,wall,uncertainty,start,end):
    game_package(package)
    if kind not in KINDS or mode not in MODES or not all(token(v) for v in (source,workload,config,profile)): raise ValueError('Missing counter provenance/workload/configuration')
    if not positive(advance) or not positive(wall) or wall<10 or not positive(uncertainty) or uncertainty>=wall: raise ValueError('Positive advance, at least 10s wall time, positive timing uncertainty below duration required')
    if kind in ('verified_core_frames','vblank_counter') and type(advance) is not int: raise ValueError('Core frames must be integer count')
    if not isinstance(start,dict) or not isinstance(end,dict) or start['identity']!=end['identity']: raise ValueError('Device identity changed')
    r={'schema':'gba-1','package':package,'kind':kind,'source':source,'workload':workload,'config':config,'profile':profile,'mode':mode,'advance':advance,'wall_seconds':wall,'wall_uncertainty_seconds':uncertainty,'start':start,'end':end}
    # No generic FPS log or RTC automatically admitted. Counter semantics attested by operator.
    return r

def validated(r):
    if not isinstance(r,dict) or r.get('schema')!='gba-1': raise ValueError('Invalid GBA report')
    return make_run(*(r[k] for k in ('package','kind','source','workload','config','profile','mode','advance','wall_seconds','wall_uncertainty_seconds','start','end')))

def rate(r):
    r=validated(r); a,w,u=r['advance'],r['wall_seconds'],r['wall_uncertainty_seconds']; scale=GBA_HZ if r['kind']!='game_clock_seconds' else 1
    return {'speedup_x':a/w/scale,'timing_low_x':a/(w+u)/scale,'timing_high_x':a/(w-u)/scale,'core_frames_per_second':a/w if r['kind']=='verified_core_frames' else None,'vblank_events_per_second':a/w if r['kind']=='vblank_counter' else None}

def issues(runs):
    runs=[validated(r) for r in runs]; first=runs[0]; out=[]
    for k in ('package','kind','source','workload','config'):
        if any(r[k]!=first[k] for r in runs): out.append(k+' mismatch')
    snaps=[r[k] for r in runs for k in ('start','end')]; c=[s['context'] for s in snaps]
    if any(s['identity']!=snaps[0]['identity'] for s in snaps): out.append('Device mismatch')
    boot=[x.get('boot_id') for x in c]
    if any(not isinstance(v,str) or not re.fullmatch(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}',v) for v in boot) or len(set(boot))!=1: out.append('Boot unknown/changed')
    for key in ('AC powered','USB powered','Wireless powered'):
        vals=[x.get('power',{}).get(key) for x in c]
        if any(type(v) is not bool for v in vals) or len(set(vals))!=1: out.append(key+' unknown/changed')
    for key in ('screen_brightness','screen_brightness_mode','low_power','peak_refresh_rate','min_refresh_rate'):
        vals=[x.get('settings',{}).get(key) for x in c]
        # Refresh settings may be absent on fixed-rate devices; mark unknown explicitly.
        if any(not isinstance(v,str) or not re.fullmatch(r'\d+(?:\.\d+)?',v) for v in vals) or len(set(vals))!=1: out.append(key+' unknown/changed')
    temps=[x.get('temperature_c') for x in c]
    if any(type(v) not in (int,float) or not math.isfinite(v) for v in temps) or max(temps)-min(temps)>3: out.append('Temperature unknown or spread >3 C')
    if any(type(x.get('thermal_status')) is not int or not 0<=x['thermal_status']<=1 for x in c): out.append('Thermal status unknown or elevated; not proof of clock throttling')
    for r in runs:
        a,b=(r[k]['context'] for k in ('start','end'))
        if not a.get('pid') or a['pid']!=b.get('pid'): out.append('Process unknown/changed within trial')
        u,v=a.get('uptime_seconds'),b.get('uptime_seconds')
        if not positive(u) or not positive(v) or v-u<r['wall_seconds']-r['wall_uncertainty_seconds'] or v-u>r['wall_seconds']+120: out.append('Uptime incompatible with measured interval')
    return sorted(set(out))

def compare(calibration,baseline,candidate):
    if not all(isinstance(g,list) and 3<=len(g)<=20 for g in (calibration,baseline,candidate)): raise ValueError('Use 3–20 trials per group')
    groups=[[validated(r) for r in g] for g in (calibration,baseline,candidate)]
    c,b,a=groups; allruns=c+b+a; warnings=issues(allruns)
    if any(r['mode']!='normal' for r in c) or len({r['mode'] for r in b+a})!=1: warnings.append('Calibration must be normal; compare identical modes')
    if any(len({r['profile'] for r in g})!=1 for g in groups) or b[0]['profile']==a[0]['profile']: warnings.append('Use consistent distinct baseline/candidate profile labels')
    if len({json.dumps(r,sort_keys=True) for r in allruns})!=len(allruns): warnings.append('Duplicate trials')
    # Sequential captures must not overlap on the same boot. No inferred causal gain.
    intervals=[(r['start']['context'].get('uptime_seconds'),r['end']['context'].get('uptime_seconds')) for r in allruns]
    if all(positive(x) for pair in intervals for x in pair):
        intervals.sort()
        if any(y[0]<x[1] for x,y in zip(intervals,intervals[1:])): warnings.append('Overlapping capture intervals')
    rates=[[rate(r) for r in g] for g in groups]
    if any(not .90<=x['speedup_x']<=1.10 for x in rates[0]): warnings.append('Normal-speed calibration outside 0.90–1.10x')
    med=[statistics.median(x['speedup_x'] for x in g) for g in rates]
    return {'matched_context':not warnings,'warnings':sorted(set(warnings)),'calibration_median_x':med[0],'baseline_median_x':med[1],'candidate_median_x':med[2], 'observed_change_percent':100*(med[2]/med[1]-1), 'trials':rates,'note':'Manual observations; source must count completed emulated frames, observed guest VBlank events or frame-driven game time, not RTC, UI FPS or video presents. Calibration does not prove semantics. Timing bounds exclude counter quantization; no causality claim.'}

def hex_advance(start,end):
    if not all(isinstance(x,str) and re.fullmatch(r'[0-9a-fA-F]{8}',x) for x in (start,end)): raise ValueError('Enter exactly eight hexadecimal digits')
    delta=int(end,16)-int(start,16)
    if delta<=0: raise ValueError('Counter stalled, wrapped or reset; repeat trial')
    return delta

def audit_config(raw):
    # Explicit keys only. Duplicate definitions are ambiguous; no universal optimum asserted.
    keys={'fastforward_ratio':'Verify desired cap; keep it fixed for matched trials.',
          'fastforward_frameskip':'Compare enabled/disabled if supported; output skipping is not core speed.',
          'video_threaded':'A/B test threading; may change latency or throughput.',
          'rewind_enable':'Test disabling rewind if enabled and not needed; preserve saves.',
          'run_ahead_enabled':'Test disabling run-ahead if enabled; this may increase input latency.',
          'audio_sync':'Keep normal-play audio stable; test separately, not a blanket recommendation.',
          'video_vsync':'Keep display pacing fixed unless it is the intentional test variable.',
          'video_driver':'Compare supported renderer only; preserve existing config.'}
    out={}
    for k,note in keys.items():
        matches=re.findall(r'^\s*'+k+r'\s*=\s*(?:"([^"\r\n]*)"|([^#\r\n]*))\s*(?:#.*)?$',raw,re.M)
        value=(matches[0][0] or matches[0][1]).strip() if len(matches)==1 else None
        out[k]={'value':value,'status':'observed' if len(matches)==1 else 'ambiguous' if matches else 'unknown','experiment':note}
    return out

def main():
    p=argparse.ArgumentParser(description=__doc__); s=p.add_subparsers(dest='cmd',required=True)
    c=s.add_parser('capture'); c.add_argument('--adb',default='adb.exe'); c.add_argument('--package',required=True); c.add_argument('--kind',choices=KINDS,required=True); c.add_argument('--source',required=True); c.add_argument('--workload',required=True); c.add_argument('--config',required=True); c.add_argument('--profile',required=True); c.add_argument('--mode',choices=MODES,required=True); c.add_argument('--output',required=True)
    cfg=s.add_parser('audit-config'); cfg.add_argument('file'); d=s.add_parser('compare');
    for k in ('calibration','baseline','candidate'): d.add_argument('--'+k,nargs='+',required=True)
    a=p.parse_args()
    if a.cmd=='audit-config':
        print(json.dumps(audit_config(Path(a.file).read_text(encoding='utf-8')),indent=2)); return
    if a.cmd=='compare':
        def read(paths): return [json.loads(Path(f).read_text(encoding='utf-8')) for f in paths]
        print(json.dumps(compare(read(a.calibration),read(a.baseline),read(a.candidate)),indent=2,allow_nan=False)); return
    if Path(a.output).exists(): raise FileExistsError(a.output)
    adb=ADB(a.adb); start=snapshot(adb,a.package)
    input('Record the controlled interval now (no pause/save-state/RTC). Press Enter immediately after ending the observation. ')
    end=snapshot(adb,a.package)
    advance=hex_advance(input('Start hex counter: ').strip(),input('End hex counter: ').strip()) if a.kind=='vblank_counter' else (int if a.kind=='verified_core_frames' else float)(input('Observed counter advance: '))
    wall=float(input('Measured elapsed wall seconds: ')); u=float(input('Conservative wall timing uncertainty in seconds: '))
    save_report(a.output,make_run(a.package,a.kind,a.source,a.workload,a.config,a.profile,a.mode,advance,wall,u,start,end))
if __name__=='__main__':main()
