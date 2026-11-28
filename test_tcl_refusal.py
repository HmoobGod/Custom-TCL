"""Review regression: expose real errors and reconcile unchanged journal."""
import sys
import tempfile
import unittest
from pathlib import Path
from tcl_ui import ADB, ADBCommandError
import tcl_remove as r
from test_tcl_remove import Fake, P, Q

class RefusalFake(Fake):
    def run(self,*a):
        if a[1:3]==('pm','uninstall'):
            assert self.j.exists()
            self.writes.append(a)
            raise ADBCommandError(a,1,'User version can not delete system package ['+a[-1]+']')
        return super().run(*a)

class RefusalReview(unittest.TestCase):
    def test_error_output(self):
        adb=object.__new__(ADB);adb.path=sys.executable;adb.serial=None
        with self.assertRaises(ADBCommandError) as ctx:
            adb.run('-c','import sys; print("firmware refused"); print("detail",file=sys.stderr); sys.exit(1)')
        self.assertEqual(ctx.exception.returncode,1)
        self.assertIn('firmware refused',str(ctx.exception));self.assertIn('detail',str(ctx.exception))
    def test_refusal_recovery_is_no_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            j=Path(tmp)/'restore.json';a=RefusalFake();a.j=j
            with self.assertRaises(r.FirmwareRemovalBlockedError):r.apply(a,j,[P,Q])
            self.assertTrue(j.exists());self.assertEqual(a.rows,{P:[True,3],Q:[True,0]})
            self.assertEqual(len(a.writes),1)
            r.restore(a,j);self.assertFalse(j.exists());self.assertEqual(len(a.writes),1)
    def test_refusal_matches_specific_message(self):
        self.assertTrue(r.is_firmware_removal_refusal('User version can not delete system package'))
        self.assertFalse(r.is_firmware_removal_refusal('Failure [DELETE_FAILED_DEVICE_POLICY_MANAGER]'))
