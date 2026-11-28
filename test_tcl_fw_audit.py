import io
import struct
import unittest
import zipfile

import tcl_fw_audit as fw
from tcl_remove import RECOMMENDED

P = RECOMMENDED[0]


def _uleb128(val):
    out = bytearray()
    while True:
        b = val & 0x7F
        val >>= 7
        if val:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _build_minimal_dex(class_descriptor, method_name, literal_string):
    """Build a valid minimal DEX 035 binary with a single method loading literal_string via const-string."""
    strings = [class_descriptor, method_name, literal_string]
    # Header (112) + string_ids (3*4=12) + type_ids (1*4=4) + method_ids (1*8=8) + class_defs (1*32=32) = 168
    string_ids_off = 112
    type_ids_off = string_ids_off + len(strings) * 4
    method_ids_off = type_ids_off + 4
    class_defs_off = method_ids_off + 8
    data_off = class_defs_off + 32

    data = bytearray()
    str_data_offs = []
    for s in strings:
        str_data_offs.append(data_off + len(data))
        raw = s.encode('utf-8')
        data += _uleb128(len(s)) + raw + b'\x00'
    while len(data) % 4:
        data.append(0)

    # code_item: registers=1, ins=0, outs=0, tries=0, debug_off=0, insns_size=3 (const-string v0, string@2; return-void)
    code_off = data_off + len(data)
    insns = struct.pack('<HHH', 0x001A, 2, 0x000E)
    data += struct.pack('<HHHHII', 1, 0, 0, 0, 0, 3) + insns
    while len(data) % 4:
        data.append(0)

    # class_data_item: 0 static, 0 instance, 1 direct method (diff=0, access=1, code_off), 0 virtual
    class_data_off = data_off + len(data)
    data += _uleb128(0) + _uleb128(0) + _uleb128(1) + _uleb128(0)
    data += _uleb128(0) + _uleb128(1) + _uleb128(code_off)

    file_size = data_off + len(data)
    header = bytearray(112)
    header[0:8] = b'dex\n035\x00'
    struct.pack_into('<I', header, 32, file_size)
    struct.pack_into('<I', header, 36, 112)
    struct.pack_into('<I', header, 40, 0x12345678)
    struct.pack_into('<II', header, 56, len(strings), string_ids_off)
    struct.pack_into('<II', header, 64, 1, type_ids_off)
    struct.pack_into('<II', header, 88, 1, method_ids_off)
    struct.pack_into('<II', header, 96, 1, class_defs_off)

    string_ids = b''.join(struct.pack('<I', o) for o in str_data_offs)
    type_ids = struct.pack('<I', 0)
    method_ids = struct.pack('<HHI', 0, 0, 1)
    class_defs = struct.pack('<IIIIIIII', 0, 1, 0xFFFFFFFF, 0, 0xFFFFFFFF, 0, class_data_off, 0)
    return bytes(header) + string_ids + type_ids + method_ids + class_defs + bytes(data)


class AuditFakeADB:
    def __init__(self, installed=True, enabled=3, hidden=False, suspended=False):
        self.installed = installed
        self.enabled = enabled
        self.hidden = hidden
        self.suspended = suspended
        self.writes = []

    def identity(self):
        return {'serial': 'fixture', 'firmware': 'TCL/8188X2_CA/Venus_WF_NA_OM:14/UP1A.231005.007/8REI:user/release-keys', 'model': '8188X'}

    def run(self, *a):
        if a[1:3] == ('dumpsys', 'package'):
            pkg = a[-1]
            extra = 'UPDATED_SYSTEM_APP' if pkg == 'com.google.android.apps.maps' else ''
            return (
                f'Package [{pkg}] (x):\n'
                f'  pkgFlags=[ SYSTEM {extra} ]\n'
                f'  User 0: ceDataInode=4023 installed={str(self.installed).lower()} '
                f'hidden={str(self.hidden).lower()} suspended={str(self.suspended).lower()} '
                f'stopped=false enabled={self.enabled}\n'
                f'  User 0:\n'
            )
        if a[1:4] == ('pm', 'list', 'packages'):
            return 'package:moe.shizuku.privileged.api\npackage:org.samo_lego.canta\npackage:' + P
        if a[1] == 'getprop':
            return {
                'ro.build.type': 'user',
                'ro.build.tags': 'release-keys',
                'ro.board.platform': 'mt6768',
                'ro.hardware': 'mt6768',
                'ro.boot.verifiedbootstate': 'green',
                'ro.boot.flash.locked': '1',
                'ro.boot.vbmeta.device_state': 'locked',
                'ro.oem_unlock_supported': '1',
                'sys.oem_unlock_allowed': '0',
                'ro.boot.dynamic_partitions': 'true',
                'ro.build.ab_update': 'true',
                'ro.boot.slot_suffix': '_a',
                'ro.treble.enabled': 'true',
                'ro.vndk.version': '34',
            }.get(a[2], '')
        if a[1:3] == ('pm', 'path') and a[3] == 'com.android.dynsystem':
            return 'package:/system/priv-app/DynamicSystemInstallationService/DynamicSystemInstallationService.apk'
        if a[1] == 'ls':
            return 'com.tcl.uninstall.protect.xml\nprivapp-permissions-platform.xml\n' if a[2] == '/system/etc/permissions' else ''
        raise AssertionError(a)


class FirmwareAuditTests(unittest.TestCase):
    def test_dex_gate_attribution_shell_only_in_jar(self):
        dex = _build_minimal_dex(
            'Lcom/android/server/pm/PackageManagerShellCommand;',
            'runUninstall',
            'User version can not delete system package [',
        )
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as zf:
            zf.writestr('classes.dex', dex)
        res = fw.scan_framework_bytes(buf.getvalue(), source_name='/system/framework/services.jar')
        self.assertEqual(res['gate_location'], 'shell_command_only')
        self.assertEqual(res['shizuku_canta_verdict'], 'viable_candidate_for_controlled_test')
        self.assertEqual(res['attributions'][0]['method'], 'runUninstall')

    def test_dex_gate_attribution_service_wide_in_vdex(self):
        dex = _build_minimal_dex(
            'Lcom/android/server/pm/DeletePackageHelper;',
            'deletePackageVersionedInternal',
            'User version can not delete system package [',
        )
        vdex = b'vdex027\x00' + b'\x00' * 24 + dex + b'\x00' * 16
        res = fw.scan_framework_bytes(vdex, source_name='/system/framework/oat/arm64/services.vdex')
        self.assertEqual(res['gate_location'], 'framework_service_wide')
        self.assertEqual(res['shizuku_canta_verdict'], 'expected_blocked_same_framework_gate')
        self.assertEqual(res['attributions'][0]['method'], 'deletePackageVersionedInternal')

    def test_audit_framework_gate_readonly_pull_and_policy_scan(self):
        dex = _build_minimal_dex(
            'Lcom/android/server/pm/PackageInstallerService;',
            'uninstall',
            'User version can not delete system package [',
        )
        adb = AuditFakeADB()

        def fake_pull(_adb, rpath, local):
            if rpath.endswith('services.vdex'):
                local.write_bytes(b'vdex027\x00' + dex)
                return True
            return False

        report = fw.audit_framework_gate(adb, pull_fn=fake_pull)
        self.assertEqual(report['gate_location'], 'framework_service_wide')
        self.assertEqual(report['oem_policy_xml_candidates'], ['/system/etc/permissions/com.tcl.uninstall.protect.xml'])
        self.assertFalse(adb.writes)

    def test_verify_actual_uninstall_distinguishes_disabled_from_uninstalled(self):
        disabled_adb = AuditFakeADB(installed=True, enabled=3)
        res = fw.verify_actual_uninstall(disabled_adb, P)
        self.assertFalse(res['actual_user0_uninstalled'])
        self.assertEqual(res['status'], 'disabled_not_uninstalled')

        uninstalled_adb = AuditFakeADB(installed=False, enabled=0)
        res2 = fw.verify_actual_uninstall(uninstalled_adb, P)
        self.assertTrue(res2['actual_user0_uninstalled'])
        self.assertEqual(res2['status'], 'actual_user0_uninstalled')

    def test_shizuku_canta_readiness_and_customization_feasibility(self):
        adb = AuditFakeADB(installed=True, enabled=3)
        sc = fw.shizuku_canta_readiness(adb, [P])
        self.assertEqual(sc['shizuku_installed'], ['moe.shizuku.privileged.api'])
        self.assertEqual(sc['canta_installed'], ['org.samo_lego.canta'])
        self.assertFalse(sc['packages'][P]['actual_user0_uninstalled'])

        feas = fw.customization_feasibility(adb)
        self.assertTrue(feas['bootloader_locked_reported'])
        self.assertTrue(feas['dsu_package_present'])
        self.assertIn('com.google.android.apps.maps', feas['manufacturer_supported_mechanisms']['pm_uninstall_system_updates']['applicable_reviewed_packages'])
        self.assertFalse(adb.writes)


if __name__ == '__main__':
    unittest.main()
