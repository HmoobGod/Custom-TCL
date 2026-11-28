"""Read-only scoped alarm/job evidence. Counts visible matching lines, not wakeups."""
import argparse
import json
import re
from tcl_ui import ADB
from tcl_system import OBSERVE, optional
from tcl_profiles import vendor_runtime
from tcl_benchmark import save_report

PROTECTED={'com.tct.reducesar','com.tct.smart.aota','com.tct.systemservice','com.tcl.ttvs','com.tcl.guard'}
def mentions(raw,package,kind):
    if not raw or re.search(r'permission denial|permission denied|not found|can.t find service|error:',raw,re.I): return None
    # Recognize expected sections, but count only matching visible record lines, not exhaustive jobs or alarms.
    header=r'Alarm Stats:|Pending alarm batches:|Current Alarm Manager state:' if kind=='alarm' else r'Registered jobs:|JobScheduler service|Active jobs:'
    if not re.search(header,raw,re.I): return None
    boundary=r'(?<![\w.])'+re.escape(package)+r'(?![\w.])'
    marker=r'Alarm\{' if kind=='alarm' else r'\bJOB\s+#'
    return sum(bool(re.search(boundary,line) and re.search(marker,line)) for line in raw.splitlines())
def collect(adb,packages=OBSERVE):
    if not packages or len(set(packages))!=len(packages) or not set(packages)<=set(OBSERVE): raise ValueError('Select observation packages only')
    ident=adb.identity(); alarm=optional(adb,'dumpsys','alarm'); jobs=optional(adb,'dumpsys','jobscheduler'); rows=[]
    for p in packages:
        a,j=mentions(alarm,p,'alarm'),mentions(jobs,p,'job'); runtime=vendor_runtime(adb,p)
        rows.append({'package':p,'alarm_record_line_matches':a,'job_record_line_matches':j,'runtime':runtime,'classification':'protected' if p in PROTECTED else 'insufficient_evidence' if a is None or j is None else 'observation_only','disable_authorized':False})
    if adb.identity()!=ident: raise RuntimeError('Device changed')
    return {'read_only':True,'records':rows,'note':'Partial snapshots, not wakeup rates, complete dependency audit or evidence of safe disablement. Zero matches is not zero activity.'}
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--adb',default='adb.exe');p.add_argument('--output',required=True);a=p.parse_args();save_report(a.output,collect(ADB(a.adb)))
if __name__=='__main__':main()
