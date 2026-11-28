"""Synthetic regression fixtures: no owner report or identifiers embedded."""
import unittest
from test_tcl_remove import Fake, P
from test_tcl_gemini_diag import MOCK_DUMPSYS_TTVS
import tcl_remove as removal
import tcl_system as system
import tcl_gemini_diag as diag

class FirmwareRows(unittest.TestCase):
    def fake(self, suffix='', change=lambda s:s):
        a=Fake(); run=a.run
        def wrapped(*args):
            result=run(*args)
            if args[1:3]==('dumpsys','package'):
                return change(result)+suffix
            return result
        a.run=wrapped
        return a
    def test_empty_query_heading(self):
        a=self.fake('\nQueries:\n  queryable via interaction:\n    User 0:\n  queryable via uses-library:\n')
        self.assertEqual(removal.inspect(a,P)[1:],(True,3))
        self.assertEqual(system.package_state(a,P),3)
    def test_empty_heading_with_spaces_crlf(self):
        a=self.fake('\r\n    User 0:   \r\n  next section:\r\n')
        self.assertEqual(removal.inspect(a,P)[1:],(True,3))
    def test_two_actual_rows_refused(self):
        a=self.fake('\n User 0: installed=false enabled=0\n')
        for f in (removal.inspect,system.package_state):
            with self.assertRaises(RuntimeError):f(a,P)
    def test_empty_only_refused(self):
        a=self.fake('\n Queries:\n  User 0:\n  next section:\n',lambda s:s.split(' User 0:')[0])
        with self.assertRaises(RuntimeError):removal.inspect(a,P)
    def test_private_flag_alias(self):
        a=self.fake(change=lambda s:s.replace('privateFlags=','privatePkgFlags='))
        self.assertEqual(removal.inspect(a,P)[1:],(True,3))
        a.private='PRIVILEGED'
        with self.assertRaises(RuntimeError):removal.inspect(a,P)
    def test_updated_hidden_factory_refused(self):
        a=self.fake(f'\nHidden system packages:\n Package [{P}] (y):\n User 0: installed=true enabled=0\n')
        a.flags='SYSTEM UPDATED_SYSTEM_APP'
        with self.assertRaisesRegex(RuntimeError,'Updated system app'):removal.inspect(a,P)
    def test_readonly_diagnostics(self):
        raw=MOCK_DUMPSYS_TTVS+'\nQueries:\n  User 0:\n  next section:\n'
        self.assertTrue(diag.parse_dumpsys_package('com.tcl.ttvs',raw).installed)
