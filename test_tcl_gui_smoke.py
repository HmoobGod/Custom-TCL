"""Desktop smoke test; skipped on hosts without a window server."""
import time
import unittest
import tkinter as tk
from tcl_gui import App

class DesktopSmoke(unittest.TestCase):
    def test_worker_result_and_error(self):
        try:root=tk.Tk()
        except tk.TclError:self.skipTest('No display server')
        try:
            app=App(root); root.update(); app.start(lambda:{'ok':True})
            def settle():
                deadline=time.monotonic()+3
                while app.busy and time.monotonic()<deadline:
                    root.update();time.sleep(.02)
                self.assertFalse(app.busy)
            settle();self.assertEqual(app.last,{'ok':True});self.assertIn('true',app.text.get('1.0','end'))
            def fail():raise RuntimeError('synthetic disconnect')
            app.start(fail);settle();self.assertIsNone(app.last);self.assertIn('synthetic disconnect',app.text.get('1.0','end'))
        finally:root.destroy()
