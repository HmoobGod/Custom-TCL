"""Windows-friendly Tk desktop shell for existing read-only TCL tools."""
import json
import queue
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from pathlib import Path
from tcl_ui import ADB, FIRMWARE, preview
from tcl_system import APPROVED, OBSERVE, package_state, sample
from tcl_gemini_diag import run_full_diagnostics, default_adb_runner
from tcl_benchmark import collect, compare, load, save_report
from tcl_profiles import GAMES, MODES, ART_TARGETS, game_status, apply_game, restore_game, art_plan, vendor_runtime
from tcl_frames import capture as frame_capture
from tcl_ui import apply as apply_ui, restore as restore_ui
from tcl_gba_workbench import Trial, SealedTrial, clone_config, OPTIONS
from tcl_gba_bench import compare as gba_compare
from tcl_vendor_evidence import collect as vendor_evidence
from tcl_system import apply as apply_packages, restore as restore_packages
from tcl_remove import RECOMMENDED, ADVANCED, catalog as removal_catalog, preview as removal_preview, operation as removal_operation
from tcl_oem import DISABLE_CANDIDATES as CANDIDATES, UPDATED_OPTIONAL, read_ledger, preview as oem_preview, apply as oem_apply, restore as oem_restore
from tcl_background import TARGETS as BACKGROUND_TARGETS, preview as background_preview, apply as background_apply, restore as background_restore
from tcl_ota import ReadOnlyOTA, capture as ota_capture
from tcl_8rem import ExactReadOnly, ScopedOTA, migrate_optional
from tcl_mtk_perf import DOWNSCALES, probe_mt8786, preview_gpu_intervention, gpu_operation
from tcl_optimize import quick_preview, apply_quick, restore_quick, nps_probe, apply_nps, restore_nps


def overview(adb):
    ident=adb.identity()
    packages={}
    for p in sorted(APPROVED)+list(OBSERVE):
        try: state=package_state(adb,p)
        except Exception: state=None
        packages[p]={'enabled_state':state,'category':'previously approved' if p in APPROVED else 'observation only'}
    result={'model':ident['model'],'firmware':ident['firmware'],'animations':preview(adb),'packages':packages}
    if adb.identity()!=ident: raise RuntimeError('Device changed')
    return result


class App:
    def __init__(self, root, adb_factory=ADB):
        self.root=root; self.adb_factory=adb_factory; self.events=queue.Queue(); self.busy=False; self.last=None
        self.adb=tk.StringVar(value=str(Path('adb.exe').resolve())); self.workload=tk.StringVar(value='Idle, screen on'); self.profile=tk.StringVar(value='Before'); self.count=tk.StringVar(value='5'); self.seconds=tk.StringVar(value='5'); self.status=tk.StringVar(value='Ready — changes require confirmation'); self.game=tk.StringVar(value=GAMES[0]); self.mode=tk.StringVar(value='performance'); self.art=tk.StringVar(value=ART_TARGETS[0]); self.vendor_pkg=tk.StringVar(value=OBSERVE[0]); self.package=tk.StringVar(value=sorted(APPROVED)[0])
        self.oem=tk.StringVar(value=next(iter(CANDIDATES)))
        self.removal=tk.StringVar(value=RECOMMENDED[0]); self.background=tk.StringVar(value=BACKGROUND_TARGETS[0]); self.downscale=tk.StringVar(value='0.8')
        root.title('Custom-TCL | Performance Workbench'); root.geometry('1050x860'); root.minsize(690,500)
        frame=ttk.Frame(root,padding=16); frame.pack(fill='both',expand=True)
        ttk.Label(frame,text='Custom-TCL Performance Workbench',font=('Segoe UI',18,'bold')).pack(anchor='w')
        ttk.Label(frame,text='8188X • 8REI / scoped 8REM optional-app, background and UI profiles').pack(anchor='w',pady=(0,12))
        row=ttk.Frame(frame); row.pack(fill='x'); ttk.Label(row,text='ADB executable').pack(side='left'); ttk.Entry(row,textvariable=self.adb).pack(side='left',fill='x',expand=True,padx=8); ttk.Button(row,text='Browse',command=self.browse).pack(side='left')
        bar=ttk.Frame(frame); bar.pack(fill='x',pady=10); self.buttons=[]
        self.button(bar,'Detect / preview',lambda:self.run_device(overview)); self.button(bar,'Performance sample',lambda:self.run_device(lambda a:sample(a,5))); self.button(bar,'ART / vendor / GPU',lambda:self.run_device(self.vendor)); self.button(bar,'MT8786 probe',lambda:self.run_device(probe_mt8786))
        ota=ttk.Frame(frame);ota.pack(fill='x');self.button(ota,'8REM compatibility / recovery check',self.ota_check);self.button(ota,'Migrate optional journal',self.ota_migrate)
        quick=ttk.LabelFrame(frame,text='Tablet optimization — preview first',padding=6);quick.pack(fill='x',pady=4)
        self.button(quick,'Quick preview',lambda:self.run_device(quick_preview));self.button(quick,'Quick optimize',lambda:self.mutate('quick'));self.button(quick,'Undo quick',lambda:self.mutate('quick',True));self.button(quick,'NPS eligibility',lambda:self.run_device(nps_probe));self.button(quick,'Restrict NPS',lambda:self.mutate('nps'));self.button(quick,'Restore NPS',lambda:self.mutate('nps',True))
        removal=ttk.LabelFrame(frame,text='Remove unwanted factory apps — user 0, retain data',padding=6);removal.pack(fill='x',pady=4)
        remove_row=ttk.Frame(removal);remove_row.pack(fill='x')
        self.button(remove_row,'Removal list',lambda:self.run_device(removal_catalog));self.button(remove_row,'Remove recommended',lambda:self.remove_apps(True));self.button(remove_row,'Restore removed',lambda:self.remove_apps(restore=True))
        remove_row=ttk.Frame(removal);remove_row.pack(fill='x',pady=3)
        ttk.Combobox(remove_row,textvariable=self.removal,values=RECOMMENDED+ADVANCED,state='readonly',width=31).pack(side='left');self.button(remove_row,'Remove selected',self.remove_apps)
        oem=ttk.LabelFrame(frame,text='Optional app / manufacturer trials — one package at a time',padding=6);oem.pack(fill='x',pady=4)
        ttk.Combobox(oem,textvariable=self.oem,values=tuple(CANDIDATES),state='readonly',width=30).pack(side='left');self.button(oem,'Check candidate',self.oem_check);self.button(oem,'Disable candidate',lambda:self.mutate('oem'));self.button(oem,'Restore selected',lambda:self.mutate('oem',True));self.button(oem,'Restore all',lambda:self.mutate('oem',True,True))
        bg=ttk.LabelFrame(frame,text='Optional background restriction — keep app installed',padding=6);bg.pack(fill='x',pady=4)
        ttk.Combobox(bg,textvariable=self.background,values=BACKGROUND_TARGETS,state='readonly',width=30).pack(side='left');self.button(bg,'Check background',self.background_check);self.button(bg,'Restrict background',lambda:self.mutate('background'));self.button(bg,'Restore background',lambda:self.mutate('background',True))
        mtk=ttk.LabelFrame(frame,text='MT8786 GPU backbuffer scale — reversible Android 14 downscale (no FPS cap)',padding=6);mtk.pack(fill='x',pady=4)
        ttk.Combobox(mtk,textvariable=self.downscale,values=DOWNSCALES,state='readonly',width=6).pack(side='left');self.button(mtk,'GPU preview',self.gpu_preview);self.button(mtk,'Apply GPU scale',lambda:self.mtk_gpu(False));self.button(mtk,'Restore GPU scale',lambda:self.mtk_gpu(True))
        controls=ttk.LabelFrame(frame,text='Benchmark — repeat identical workload before / after',padding=8); controls.pack(fill='x')
        for i,(label,var,width) in enumerate([('Workload',self.workload,32),('Profile',self.profile,18),('Samples',self.count,5),('Seconds',self.seconds,5)]):
            ttk.Label(controls,text=label).grid(row=0,column=i,sticky='w'); ttk.Entry(controls,textvariable=var,width=width).grid(row=1,column=i,sticky='ew',padx=(0,8)); controls.columnconfigure(i,weight=1 if i<2 else 0)
        actions=ttk.Frame(controls); actions.grid(row=2,column=0,columnspan=4,sticky='w',pady=8)
        self.button(actions,'Capture benchmark',self.capture); self.button(actions,'Compare two reports',self.compare_files); self.button(actions,'Save last result',self.save_last)
        ttk.Label(frame,text='Reports may contain device/app information. Save privately; do not upload to public GitHub.').pack(anchor='w',pady=(8,0))
        opt=ttk.LabelFrame(frame,text='Experimental profiles — explicit confirmation; review before hardware use',padding=6);opt.pack(fill='x',pady=4)
        row=ttk.Frame(opt);row.pack(fill='x');ttk.Combobox(row,textvariable=self.game,values=GAMES,state='readonly',width=30).pack(side='left');ttk.Combobox(row,textvariable=self.mode,values=MODES,state='readonly',width=13).pack(side='left',padx=4)
        self.button(row,'Game status',self.game_status);self.button(row,'Apply mode',lambda:self.mutate('game'));self.button(row,'Restore mode',lambda:self.mutate('game',True));self.button(row,'UI frames',self.frames)
        row=ttk.Frame(opt);row.pack(fill='x',pady=4);ttk.Combobox(row,textvariable=self.package,values=sorted(APPROVED),state='readonly',width=39).pack(side='left');self.button(row,'Disable approved',lambda:self.mutate('packages'));self.button(row,'Restore packages',lambda:self.mutate('packages',True));self.button(row,'0.5x UI',lambda:self.mutate('ui'));self.button(row,'Restore UI',lambda:self.mutate('ui',True))
        row=ttk.Frame(opt);row.pack(fill='x');ttk.Combobox(row,textvariable=self.art,values=ART_TARGETS,state='readonly',width=27).pack(side='left');self.button(row,'ART plan only',self.art_plan);ttk.Combobox(row,textvariable=self.vendor_pkg,values=OBSERVE,state='readonly',width=25).pack(side='left');self.button(row,'Vendor runtime',self.vendor_runtime)
        row=ttk.Frame(opt);row.pack(fill='x',pady=4);self.button(row,'GBA counter trial',self.gba_trial);self.button(row,'Compare GBA trials',self.gba_compare);self.button(row,'Export config experiment',self.config_experiment);self.button(row,'Vendor evidence',lambda:self.run_device(vendor_evidence))
        ttk.Label(frame,text='Preserve legacy journals. Do not run concurrent CLI mutation sessions.').pack(anchor='w')
        output=ttk.Frame(frame); output.pack(fill='both',expand=True,pady=8); self.text=tk.Text(output,wrap='none',font=('Consolas',10),state='disabled'); self.text.pack(side='left',fill='both',expand=True); scroll=ttk.Scrollbar(output,orient='vertical',command=self.text.yview); scroll.pack(side='right',fill='y'); self.text.configure(yscrollcommand=scroll.set); horiz=ttk.Scrollbar(frame,orient='horizontal',command=self.text.xview); horiz.pack(fill='x'); self.text.configure(xscrollcommand=horiz.set)
        ttk.Label(frame,textvariable=self.status).pack(anchor='w'); root.protocol('WM_DELETE_WINDOW',self.close); root.after(100,self.poll)

    def button(self,parent,label,fn):
        b=ttk.Button(parent,text=label,command=fn); b.pack(side='left',padx=(0,6)); self.buttons.append(b)
    def browse(self):
        f=filedialog.askopenfilename(title='Select adb.exe');
        if f:self.adb.set(f)
    def ota_check(self):
        path=self.adb.get().strip();game=self.game.get();art=self.art.get()
        self.start(lambda:ota_capture(ReadOnlyOTA(path),Path.home()/'.custom-tcl',game,art))
    def ota_migrate(self):
        if self.busy:return
        if not messagebox.askyesno("8REM recovery migration","Back up and rebind the existing optional-app recovery journal to verified 8REM? No tablet writes; disabled apps stay disabled."):return
        path=self.adb.get().strip(); self.start(lambda:migrate_optional(ExactReadOnly(path),Path.home()/'.custom-tcl'))
    def scoped_device(self,fn):
        path=self.adb.get().strip()
        self.start(lambda:fn(ScopedOTA(path)))
    def vendor(self,a):
        # Existing collector gets an explicitly pinned runner; never call its CLI.
        a.identity()
        return run_full_diagnostics(lambda args:default_adb_runner(args,adb_path=a.path,serial=a.serial))
    def game_status(self):
        p=self.game.get(); self.run_device(lambda a:game_status(a,p))
    def art_plan(self):
        p=self.art.get(); self.run_device(lambda a:art_plan(a,p))
    def vendor_runtime(self):
        p=self.vendor_pkg.get(); self.run_device(lambda a:vendor_runtime(a,p))
    def frames(self):
        p=self.game.get(); self.run_device(lambda a:frame_capture(a,p,10))
    def gba_trial(self):
        from tkinter import simpledialog
        if self.busy:return
        p=self.game.get(); path=self.adb.get().strip()
        vals=[]
        for label in ('Counter source / ROM hash','Workload','Fixed emulator version and settings','Profile (one intended change)','Mode: normal or fast_forward'):
            v=simpledialog.askstring('GBA trial',label,parent=self.root)
            if v is None:return
            vals.append(v)
        if not messagebox.askokcancel('GBA trial','Open the original counter ROM on the tablet. After context capture, record the start/end counter and external stopwatch time without pausing or changing settings. No tablet writes.'):return
        self.start(lambda:Trial(self.adb_factory(path),p,*vals))
    def gba_finish(self,trial):
        from tkinter import simpledialog
        if not messagebox.askokcancel('Start observation','Context captured. Perform the timed observation now, then click OK immediately after it ends.'):return
        self.start(trial.seal)
    def gba_record(self, sealed):
        from tkinter import simpledialog
        trial=sealed.trial
        vals=[]
        for label in ('Start eight-digit hexadecimal counter','End eight-digit hexadecimal counter','Elapsed wall seconds (>=10)','Conservative timing uncertainty (seconds)'):
            v=simpledialog.askstring('Observation',label,parent=self.root)
            if v is None:return
            vals.append(v)
        try:wall,u=float(vals[2]),float(vals[3])
        except ValueError:messagebox.showerror('Invalid interval','Enter numeric wall time and uncertainty');return
        self.start(lambda:trial.finish(vals[0].strip(),vals[1].strip(),wall,u))
    def gba_compare(self):
        groups=[]
        for label in ('Normal calibration','Fast-forward baseline','Fast-forward candidate'):
            paths=filedialog.askopenfilenames(title=label+' (3–20 trials)',filetypes=[('JSON','*.json')])
            if not paths:return
            groups.append(paths)
        self.start(lambda:gba_compare(*[[json.loads(Path(p).read_text(encoding='utf-8')) for p in paths] for paths in groups]))
    def config_experiment(self):
        from tkinter import simpledialog
        a=filedialog.askopenfilename(title='Original local RetroArch config')
        if not a:return
        key=simpledialog.askstring('Config experiment','One key: '+', '.join(OPTIONS),parent=self.root)
        if key is None:return
        value=simpledialog.askstring('Config experiment','Candidate value: true or false',parent=self.root)
        if value is None:return
        b=filedialog.asksaveasfilename(title='New private copy (never overwrite)',defaultextension='.cfg')
        if b:self.start(lambda:clone_config(a,b,key,value))
    def remove_apps(self,recommended=False,restore=False):
        if self.busy:return
        packages=RECOMMENDED if recommended else (self.removal.get(),)
        advanced=not restore and any(p in ADVANCED for p in packages)
        if advanced and not messagebox.askyesno('Advanced removal','Do you not need this app, and have you successfully disabled, tested normal device functionality, and restored this exact package? Its dependencies are not certified safe.'):return
        if not messagebox.askyesno('Removal authorization','Restore all apps recorded by this removal ledger?' if restore else 'Remove from Android user 0 with data retention (not firmware deletion):\n'+ '\n'.join(packages)+'\nReview eligibility first; install-existing is intended recovery, not a full backup. Proceed?'):return
        self.run_device(lambda a:removal_operation(a,Path.home()/'.custom-tcl','restore' if restore else 'remove',packages,advanced))
    def background_check(self):
        p=self.background.get();self.scoped_device(lambda a:background_preview(a,p))
    def gpu_preview(self):
        p=self.game.get();d=self.downscale.get();self.run_device(lambda a:preview_gpu_intervention(a,p,d))
    def mtk_gpu(self,restore=False):
        if self.busy:return
        p=self.game.get();d=self.downscale.get()
        msg='Restore recorded GPU overlay and original game mode?' if restore else f'Apply Android 14 GPU backbuffer downscale ({d}) for {p}?\nRestart target app after applying; benefit depends on app/OEM support. Uses package-specific overlay; existing settings preserved or refused.'
        if not messagebox.askyesno('MT8786 GPU intervention',msg):return
        self.run_device(lambda a:gpu_operation(a,Path.home()/'.custom-tcl','restore' if restore else 'apply',p,d))
    def oem_check(self):
        p=self.oem.get();(self.scoped_device if p in ('com.google.android.apps.photos','com.google.android.apps.docs','com.google.android.apps.maps') else self.run_device)(lambda a:oem_preview(a,p))
    def mutate(self,kind,restore=False,restore_all=False):
        if self.busy:return
        p=self.background.get() if kind=='background' else self.oem.get() if kind=='oem' else self.game.get() if kind=='game' else self.package.get() if kind=='packages' else 'TCL NPS background only' if kind=='nps' else 'four approved apps + 0.5x animations' if kind=='quick' else 'animations'
        mode=self.mode.get()
        action='Restore recorded '+kind if restore else 'Apply '+kind+' '+p+(' '+mode if kind=='game' else '')
        if kind=='background' and not restore:
            action+='\nConfirm no pending uploads, sync, navigation, location sharing or offline-map downloads; background jobs and alerts may be delayed. Do not use during active navigation. Restore effective allow mode only, not missed work.'
        if kind=='oem' and restore:
            action='Restore ALL recorded optional apps' if restore_all else 'Restore only '+p
        if kind=='oem' and not restore:
            action += '\n'+CANDIDATES[p]+'\nThis is experimental, not certified safe. Review candidate evidence first.'
            if p=='com.google.android.apps.photos':
                action += '\nConfirm you do not use Google Photos on this tablet, have verified your backups, and have an alternative gallery. Disabling stops its backup and viewing functions.'
        if not messagebox.askyesno('Explicit device authorization',action+'? Experimental, not yet physically validated. This changes tablet settings; keep recovery journal.'):return
        # Fixed private directory per installation. Existing CLI journals are not migrated.
        folder=Path.home()/'.custom-tcl';folder.mkdir(exist_ok=True)
        j=folder/('TCL-'+kind+'-restore.json')
        def work(a):
            from tcl_ui import lock
            with lock(folder/'TCL-gui-operation.json'):
                if kind in ('quick','packages','oem','nps','background') and (folder/'TCL-remove-restore.json').exists():raise RuntimeError('Restore removal batch first')
                if kind=='quick':
                    if any((folder/('TCL-'+k+'-restore.json')).exists() for k in ('ui','packages')): raise RuntimeError('Restore separate GUI UI/package profiles before quick optimize/undo')
                    return restore_quick(a,j) if restore else apply_quick(a,j)
                if kind=='background':
                    if (folder/'TCL-contain-restore.json').exists(): raise RuntimeError('Resolve containment journal first')
                    return background_restore(a,j) if restore else background_apply(a,j,p)
                if kind=='oem':
                    if restore_all and a.identity()['firmware']!=FIRMWARE and not set(read_ledger(a,j)['packages'])<=UPDATED_OPTIONAL:raise RuntimeError('Unreviewed 8REM journal packages')
                    if (folder/'TCL-background-restore.json').exists():raise RuntimeError('Restore background restriction before optional app changes')
                    if not restore and (folder/'TCL-nps-restore.json').exists():raise RuntimeError('Restore NPS restriction before OEM trial')
                    return oem_restore(a,j,None if restore_all else p) if restore else oem_apply(a,j,p)
                if kind=='nps':
                    if not restore and (folder/'TCL-oem-restore.json').exists():raise RuntimeError('Restore OEM trial first')
                    return restore_nps(a,j) if restore else apply_nps(a,j)
                if kind in ('ui','packages') and (folder/'TCL-quick-restore.json').exists():raise RuntimeError('Undo quick profile first')
                if kind=='game':
                    if (folder/'TCL-gpu-intervention-restore.json').exists(): raise RuntimeError('Restore GPU scale intervention before Game Mode changes')
                    return restore_game(a,j) if restore else apply_game(a,j,p,mode)
                if kind=='packages':
                    if restore: restore_packages(a,j); return {'restored':True}
                    return {'changed':apply_packages(a,j,[p])}
                if restore: restore_ui(a,j); return {'restored':True}
                return {'changed':apply_ui(a,j)}
        # Legacy manufacturer operations retain the 8REI-only adapter. Restore all
        # uses scoped adapter on 8REM; non-Google rows are refused before writes.
        if kind in ('background','ui') or (kind=='oem' and (restore_all or p in ('com.google.android.apps.photos','com.google.android.apps.docs','com.google.android.apps.maps'))):
            self.scoped_device(work)
        else:self.run_device(work)
    def run_device(self,fn):
        path=self.adb.get().strip(); self.start(lambda:fn(self.adb_factory(path)))
    def capture(self):
        try: count,seconds=int(self.count.get()),int(self.seconds.get())
        except ValueError: messagebox.showerror('Invalid input','Samples and seconds must be integers'); return
        workload,profile=self.workload.get(),self.profile.get()
        self.run_device(lambda a:collect(a,workload,profile,count,seconds,lambda i,n:self.events.put(('progress',f'Sample {i}/{n}'))))
    def compare_files(self):
        a=filedialog.askopenfilename(title='Before benchmark',filetypes=[('JSON','*.json')]);
        if not a:return
        b=filedialog.askopenfilename(title='After benchmark',filetypes=[('JSON','*.json')]);
        if b:self.start(lambda:compare(load(a),load(b)))
    def save_last(self):
        if self.last is None: messagebox.showinfo('No result','Run a diagnostic first'); return
        p=filedialog.asksaveasfilename(defaultextension='.json',filetypes=[('JSON','*.json')]);
        if p:
            try:save_report(p,self.last); self.status.set('Saved privately: '+p)
            except Exception as e:messagebox.showerror('Save failed',str(e))
    def start(self,fn):
        if self.busy:return
        self.busy=True; self.last=None; self.status.set('Working…'); self.set_buttons('disabled')
        def worker():
            try:self.events.put(('result',fn()))
            except Exception as e:self.events.put(('error',str(e)))
        threading.Thread(target=worker,daemon=True).start()
    def set_buttons(self,state):
        for b in self.buttons:b.configure(state=state)
    def poll(self):
        while True:
            try:kind,value=self.events.get_nowait()
            except queue.Empty:break
            if kind=='progress':self.status.set(value); continue
            self.busy=False; self.set_buttons('normal'); self.status.set('Complete' if kind=='result' else 'Failed — inspect recovery journal if applying/restoring')
            if kind=='result' and isinstance(value,Trial):
                self.gba_finish(value);continue
            if kind=='result' and isinstance(value,SealedTrial):
                self.gba_record(value);continue
            if kind=='result':self.last=value
            self.text.configure(state='normal'); self.text.delete('1.0','end'); self.text.insert('1.0',json.dumps(value,indent=2) if kind=='result' else value); self.text.configure(state='disabled')
        self.root.after(100,self.poll)
    def close(self):
        if self.busy: messagebox.showinfo('Working','Wait for current operation to finish before closing.')
        else:self.root.destroy()

if __name__=='__main__':
    root=tk.Tk(); App(root); root.mainloop()
