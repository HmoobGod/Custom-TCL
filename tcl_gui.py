"""Windows-friendly Tk desktop shell for existing read-only TCL tools."""
import json
import queue
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from pathlib import Path
from tcl_ui import ADB, preview
from tcl_system import APPROVED, OBSERVE, package_state, sample
from tcl_gemini_diag import run_full_diagnostics, default_adb_runner
from tcl_benchmark import collect, compare, load, save_report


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
        self.adb=tk.StringVar(value=str(Path('adb.exe').resolve())); self.workload=tk.StringVar(value='Idle, screen on'); self.profile=tk.StringVar(value='Before'); self.count=tk.StringVar(value='5'); self.seconds=tk.StringVar(value='5'); self.status=tk.StringVar(value='Ready — no tablet writes')
        root.title('Custom-TCL | Performance Workbench'); root.geometry('920x680'); root.minsize(690,500)
        frame=ttk.Frame(root,padding=16); frame.pack(fill='both',expand=True)
        ttk.Label(frame,text='Custom-TCL Performance Workbench',font=('Segoe UI',18,'bold')).pack(anchor='w')
        ttk.Label(frame,text='8188X / 8REI • read-only diagnostics and matched-workload benchmarks').pack(anchor='w',pady=(0,12))
        row=ttk.Frame(frame); row.pack(fill='x'); ttk.Label(row,text='ADB executable').pack(side='left'); ttk.Entry(row,textvariable=self.adb).pack(side='left',fill='x',expand=True,padx=8); ttk.Button(row,text='Browse',command=self.browse).pack(side='left')
        bar=ttk.Frame(frame); bar.pack(fill='x',pady=10); self.buttons=[]
        self.button(bar,'Detect / preview',lambda:self.run_device(overview)); self.button(bar,'Performance sample',lambda:self.run_device(lambda a:sample(a,5))); self.button(bar,'ART / vendor / GPU',lambda:self.run_device(self.vendor))
        controls=ttk.LabelFrame(frame,text='Benchmark — repeat identical workload before / after',padding=8); controls.pack(fill='x')
        for i,(label,var,width) in enumerate([('Workload',self.workload,32),('Profile',self.profile,18),('Samples',self.count,5),('Seconds',self.seconds,5)]):
            ttk.Label(controls,text=label).grid(row=0,column=i,sticky='w'); ttk.Entry(controls,textvariable=var,width=width).grid(row=1,column=i,sticky='ew',padx=(0,8)); controls.columnconfigure(i,weight=1 if i<2 else 0)
        actions=ttk.Frame(controls); actions.grid(row=2,column=0,columnspan=4,sticky='w',pady=8)
        self.button(actions,'Capture benchmark',self.capture); self.button(actions,'Compare two reports',self.compare_files); self.button(actions,'Save last result',self.save_last)
        ttk.Label(frame,text='Reports may contain device/app information. Save privately; do not upload to public GitHub.').pack(anchor='w',pady=(8,0))
        ttk.Label(frame,text='Existing Apply/Restore CLI and legacy journals remain unchanged.').pack(anchor='w')
        output=ttk.Frame(frame); output.pack(fill='both',expand=True,pady=8); self.text=tk.Text(output,wrap='none',font=('Consolas',10),state='disabled'); self.text.pack(side='left',fill='both',expand=True); scroll=ttk.Scrollbar(output,orient='vertical',command=self.text.yview); scroll.pack(side='right',fill='y'); self.text.configure(yscrollcommand=scroll.set); horiz=ttk.Scrollbar(frame,orient='horizontal',command=self.text.xview); horiz.pack(fill='x'); self.text.configure(xscrollcommand=horiz.set)
        ttk.Label(frame,textvariable=self.status).pack(anchor='w'); root.protocol('WM_DELETE_WINDOW',self.close); root.after(100,self.poll)

    def button(self,parent,label,fn):
        b=ttk.Button(parent,text=label,command=fn); b.pack(side='left',padx=(0,6)); self.buttons.append(b)
    def browse(self):
        f=filedialog.askopenfilename(title='Select adb.exe');
        if f:self.adb.set(f)
    def vendor(self,a):
        # Existing collector gets an explicitly pinned runner; never call its CLI.
        a.identity()
        return run_full_diagnostics(lambda args:default_adb_runner(args,adb_path=a.path,serial=a.serial))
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
            self.busy=False; self.set_buttons('normal'); self.status.set('Complete' if kind=='result' else 'Failed — no device changes')
            if kind=='result':self.last=value
            self.text.configure(state='normal'); self.text.delete('1.0','end'); self.text.insert('1.0',json.dumps(value,indent=2) if kind=='result' else value); self.text.configure(state='disabled')
        self.root.after(100,self.poll)
    def close(self):
        if not self.busy or messagebox.askyesno('Close','A read-only capture is running. Close and discard it?'):self.root.destroy()

if __name__=='__main__':
    root=tk.Tk(); App(root); root.mainloop()
