"""GBA UI frame statistics: read-only interval counters, not emulation FPS."""
import re
import time
from tcl_profiles import game_package
from tcl_system import optional

def snapshot(adb,package):
    game_package(package)
    ident=adb.identity(); boot=optional(adb,'cat','/proc/sys/kernel/random/boot_id')
    pid=optional(adb,'pidof',package)
    raw=adb.run('shell','dumpsys','gfxinfo',package)
    # Require exactly one stats section; multi-process or reset ambiguity rejected.
    total=re.findall(r'^\s*Total frames rendered:\s*(\d+)\s*$',raw,re.M)
    jank=re.findall(r'^\s*Janky frames:\s*(\d+)\s*(?:\([^\r\n]*\))?\s*$',raw,re.M)
    starts=re.findall(r'^\s*Stats since:\s*(\d+)ns\s*$',raw,re.M)
    if len(total)!=1 or len(jank)!=1 or len(starts)!=1 or not pid or not re.fullmatch(r'\d+',pid) or not boot or not re.fullmatch(r'[0-9a-fA-F-]{36}',boot): raise RuntimeError('Frame counters or process/boot identity unavailable')
    if int(jank[0])>int(total[0]) or adb.identity()!=ident or optional(adb,'pidof',package)!=pid or optional(adb,'cat','/proc/sys/kernel/random/boot_id')!=boot: raise RuntimeError('Frame context changed')
    return {'device':ident,'boot':boot,'pid':pid,'start':starts[0],'total':int(total[0]),'jank':int(jank[0]),'time':time.monotonic()}

def delta(a,b):
    if any(a[k]!=b[k] for k in ('device','boot','pid','start')): raise RuntimeError('Frame context changed or counters reset')
    n=b['total']-a['total']; j=b['jank']-a['jank']; sec=b['time']-a['time']
    if not 0<=j<=n or sec<=0: raise RuntimeError('Invalid frame counter delta')
    return {'interval_seconds':round(sec,3),'ui_frames':n,'janky_ui_frames':j,'jank_percent':round(100*j/n,2) if n else None,'ui_frames_per_second':round(n/sec,2) if n else None,'note':'Android UI rendering only; native emulator frames and emulation speed may not be captured.'}

def capture(adb,package,seconds=10):
    if type(seconds) is not int or not 1<=seconds<=60: raise ValueError('Use 1–60 seconds')
    a=snapshot(adb,package);time.sleep(seconds);return delta(a,snapshot(adb,package))
