"""Read-only firmware gate analysis, Shizuku/Canta verification, and customization feasibility.

ACTUAL-REMOVAL-FIRST, READ-ONLY ONLY:
- Never mutates device state, never exploits vulnerabilities, never unlocks/roots/flashes.
- Pulls world-readable Android framework artifacts into a temporary local directory
  to locate the exact class/method enforcing TCL's `User version can not delete system package`
  restriction (shell-command-only vs. PackageInstallerService/DeletePackageHelper).
- Verifies actual user-0 uninstallation (`installed=false`) independently of third-party
  UI tools (such as Canta, which can misreport OEM-blocked uninstalls as successful).
- Audits exact-device customization & manufacturer-supported mechanism feasibility.
"""
import argparse
import json
import re
import struct
import subprocess
import tempfile
import zipfile
from pathlib import Path

from tcl_remove import ALLOWED, RECOMMENDED
from tcl_ui import ADB

REFUSAL_MARKERS = (
    'User version can not delete system package',
    "Failure to remove user owner's system package",
)

FRAMEWORK_TARGETS = (
    '/system/framework/services.jar',
    '/system/framework/oat/arm64/services.vdex',
    '/system/framework/oat/arm64/services.odex',
    '/system/framework/framework.jar',
)

SHIZUKU_PACKAGES = ('moe.shizuku.privileged.api',)
CANTA_PACKAGES = ('org.samo_lego.canta', 'io.github.samolego.canta')

SHELL_CLASS_HINTS = ('PackageManagerShellCommand',)
SERVICE_CLASS_HINTS = (
    'PackageInstallerService',
    'DeletePackageHelper',
    'PackageManagerService',
    'PackageInstallerSession',
)


def _read_uleb128(buf, pos):
    result = 0
    shift = 0
    while pos < len(buf):
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if (b & 0x80) == 0:
            return result, pos
        shift += 7
    raise ValueError('Truncated ULEB128')


def _parse_dex_strings_and_refs(dex, markers=REFUSAL_MARKERS):
    """Parse a single DEX buffer and attribute marker strings to (class, method)."""
    if len(dex) < 112 or not re.match(rb'^dex\n0\d\d\x00$', dex[:8]):
        return None
    file_size = struct.unpack_from('<I', dex, 32)[0]
    if file_size < 112 or file_size > len(dex):
        file_size = len(dex)
    string_ids_size, string_ids_off = struct.unpack_from('<II', dex, 56)
    type_ids_size, type_ids_off = struct.unpack_from('<II', dex, 64)
    method_ids_size, method_ids_off = struct.unpack_from('<II', dex, 88)
    class_defs_size, class_defs_off = struct.unpack_from('<II', dex, 96)

    if string_ids_off + string_ids_size * 4 > file_size:
        return None

    def get_string(idx):
        if idx >= string_ids_size:
            return ''
        off = struct.unpack_from('<I', dex, string_ids_off + idx * 4)[0]
        if off >= file_size:
            return ''
        _, start = _read_uleb128(dex, off)
        end = dex.find(b'\x00', start, file_size)
        if end < 0:
            end = file_size
        return dex[start:end].decode('utf-8', errors='replace')

    marker_lowers = [m.lower() for m in markers]
    matched_string_ids = {}
    for idx in range(string_ids_size):
        s = get_string(idx)
        sl = s.lower()
        for m, ml in zip(markers, marker_lowers):
            if ml in sl:
                matched_string_ids[idx] = s
                break

    if not matched_string_ids:
        return {'matched_strings': [], 'attributions': []}

    def get_type(tidx):
        if tidx >= type_ids_size or type_ids_off + tidx * 4 + 4 > file_size:
            return ''
        sidx = struct.unpack_from('<I', dex, type_ids_off + tidx * 4)[0]
        return get_string(sidx)

    def get_method(midx):
        if midx >= method_ids_size or method_ids_off + midx * 8 + 8 > file_size:
            return ('', '')
        cidx, _, nidx = struct.unpack_from('<HHI', dex, method_ids_off + midx * 8)
        return (get_type(cidx), get_string(nidx))

    attributions = []
    target_ids = set(matched_string_ids)
    for ci in range(class_defs_size):
        cdef_off = class_defs_off + ci * 32
        if cdef_off + 32 > file_size:
            break
        class_idx = struct.unpack_from('<I', dex, cdef_off)[0]
        class_data_off = struct.unpack_from('<I', dex, cdef_off + 24)[0]
        if class_data_off == 0 or class_data_off >= file_size:
            continue
        try:
            pos = class_data_off
            sf_sz, pos = _read_uleb128(dex, pos)
            if_sz, pos = _read_uleb128(dex, pos)
            dm_sz, pos = _read_uleb128(dex, pos)
            vm_sz, pos = _read_uleb128(dex, pos)
            for _ in range((sf_sz + if_sz) * 2):
                _, pos = _read_uleb128(dex, pos)
            class_name = get_type(class_idx)
            for count in (dm_sz, vm_sz):
                midx = 0
                for _ in range(count):
                    diff, pos = _read_uleb128(dex, pos)
                    _, pos = _read_uleb128(dex, pos)
                    code_off, pos = _read_uleb128(dex, pos)
                    midx += diff
                    if code_off == 0 or code_off + 16 > file_size:
                        continue
                    insns_size = struct.unpack_from('<I', dex, code_off + 12)[0]
                    insns_start = code_off + 16
                    insns_end = insns_start + insns_size * 2
                    if insns_end > file_size or insns_size == 0:
                        continue
                    insns = struct.unpack_from(f'<{insns_size}H', dex, insns_start)
                    hit_strings = set()
                    i = 0
                    while i < insns_size:
                        op = insns[i] & 0xFF
                        if op == 0x1A and i + 1 < insns_size and insns[i + 1] in target_ids:
                            hit_strings.add(matched_string_ids[insns[i + 1]])
                            i += 2
                            continue
                        if op == 0x1B and i + 2 < insns_size:
                            sidx = insns[i + 1] | (insns[i + 2] << 16)
                            if sidx in target_ids:
                                hit_strings.add(matched_string_ids[sidx])
                                i += 3
                                continue
                        i += 1
                    if hit_strings:
                        m_cls, m_name = get_method(midx)
                        attributions.append({
                            'class': m_cls or class_name,
                            'method': m_name,
                            'strings': sorted(hit_strings),
                        })
        except ValueError:
            continue

    return {
        'matched_strings': sorted(set(matched_string_ids.values())),
        'attributions': attributions,
    }


def _extract_embedded_dex_buffers(data):
    """Yield valid DEX slices from a raw DEX, JAR/ZIP, or VDEX binary."""
    if data[:4] == b'PK\x03\x04':
        import io
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                for name in zf.namelist():
                    if name.endswith('.dex'):
                        yield name, zf.read(name)
            return
        except zipfile.BadZipFile:
            pass
    pos = 0
    idx = 0
    while True:
        found = data.find(b'dex\n0', pos)
        if found < 0 or found + 112 > len(data):
            break
        if re.match(rb'^dex\n0\d\d\x00$', data[found:found + 8]):
            fsize = struct.unpack_from('<I', data, found + 32)[0]
            if 112 <= fsize <= len(data) - found:
                yield f'embedded_{idx}.dex', data[found:found + fsize]
                idx += 1
                pos = found + fsize
                continue
        pos = found + 4


def classify_gate_attributions(attributions, raw_marker_hits):
    classes = [a.get('class', '') for a in attributions]
    in_shell = any(any(h in c for h in SHELL_CLASS_HINTS) for c in classes)
    in_service = any(any(h in c for h in SERVICE_CLASS_HINTS) for c in classes)
    if in_shell and in_service:
        return (
            'both_shell_and_service',
            'expected_blocked_same_framework_gate',
            'Refusal string is referenced in both PackageManagerShellCommand and system server package service; Shizuku/Canta Binder uninstall is expected to hit the service-level gate.',
        )
    if in_shell:
        return (
            'shell_command_only',
            'viable_candidate_for_controlled_test',
            'Refusal string is attributed only to PackageManagerShellCommand; legitimate Binder IPC via Shizuku + Canta (PackageInstaller.uninstall) may bypass the shell wrapper. Verify with dumpsys package readback.',
        )
    if in_service:
        return (
            'framework_service_wide',
            'expected_blocked_same_framework_gate',
            'Refusal string is attributed to system server package/installer service; Shizuku/Canta (UID 2000 shell) is expected to be blocked by the same gate.',
        )
    if attributions:
        return (
            'attributed_other_class',
            'review_attributed_classes',
            'Refusal string attributed to vendor/other class; inspect class names before testing Shizuku/Canta.',
        )
    if raw_marker_hits:
        return (
            'found_in_binary_unattributed',
            'unverified_requires_decompilation_or_live_readback',
            'Refusal string found in binary artifact without DEX bytecode attribution (e.g., stripped/compressed/OAT-only); Shizuku/Canta viability remains unverified.',
        )
    return (
        'not_found_in_scanned_artifacts',
        'unverified_scan_additional_jars',
        'Refusal string not found in scanned framework artifacts; check vendor/product/system_ext framework JARs.',
    )


def scan_framework_bytes(data, source_name='artifact', markers=REFUSAL_MARKERS):
    """Pure-Python read-only scan of JAR/DEX/VDEX bytes for TCL uninstall gate."""
    raw_hits = [m for m in markers if m.encode('utf-8') in data]
    attributions = []
    dex_matched_strings = set()
    dex_count = 0
    for dex_name, dex_buf in _extract_embedded_dex_buffers(data):
        dex_count += 1
        parsed = _parse_dex_strings_and_refs(dex_buf, markers=markers)
        if not parsed:
            continue
        dex_matched_strings.update(parsed['matched_strings'])
        for attr in parsed['attributions']:
            attributions.append({'source': f'{source_name}:{dex_name}', **attr})
    location, shizuku_verdict, summary = classify_gate_attributions(attributions, raw_hits)
    return {
        'source': source_name,
        'dex_entries_scanned': dex_count,
        'raw_marker_hits': sorted(set(raw_hits)),
        'dex_matched_strings': sorted(dex_matched_strings),
        'attributions': attributions,
        'gate_location': location,
        'shizuku_canta_verdict': shizuku_verdict,
        'summary': summary,
    }


def _safe_shell(adb, *args):
    try:
        return adb.run('shell', *args)
    except Exception:
        return None


def _adb_pull_readonly(adb, remote_path, local_path):
    cmd = [adb.path] + (['-s', adb.serial] if getattr(adb, 'serial', None) else []) + ['pull', remote_path, str(local_path)]
    proc = subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=60)
    return proc.returncode == 0 and local_path.is_file() and local_path.stat().st_size > 0


def audit_framework_gate(adb, remote_paths=FRAMEWORK_TARGETS, pull_fn=None):
    """Read-only pull & scan of framework artifacts to locate TCL's uninstall gate."""
    device = adb.identity()
    pull = pull_fn or _adb_pull_readonly
    all_raw = set()
    all_attrs = []
    scanned = []
    with tempfile.TemporaryDirectory(prefix='tcl_fw_audit_') as tmpdir:
        tmp = Path(tmpdir)
        for idx, rpath in enumerate(remote_paths):
            local = tmp / f'{idx}_{Path(rpath).name}'
            if not pull(adb, rpath, local):
                scanned.append({'source': rpath, 'pulled': False})
                continue
            res = scan_framework_bytes(local.read_bytes(), source_name=rpath)
            res['pulled'] = True
            scanned.append(res)
            all_raw.update(res['raw_marker_hits'])
            all_attrs.extend(res['attributions'])
    location, shizuku_verdict, summary = classify_gate_attributions(all_attrs, sorted(all_raw))
    # Read-only check for OEM uninstall-policy XML files
    policy_files = []
    for d in ('/system/etc/permissions', '/product/etc/permissions', '/system/etc/sysconfig', '/product/etc/sysconfig'):
        listing = _safe_shell(adb, 'ls', d) or ''
        for name in listing.splitlines():
            n = name.strip()
            if n and any(k in n.lower() for k in ('tcl', 'tct', 'uninstall', 'delete', 'protect', 'bloat')):
                policy_files.append(f'{d}/{n}')
    if adb.identity() != device:
        raise RuntimeError('Device changed')
    return {
        'device': device,
        'gate_location': location,
        'shizuku_canta_verdict': shizuku_verdict,
        'summary': summary,
        'raw_marker_hits': sorted(all_raw),
        'attributions': all_attrs,
        'oem_policy_xml_candidates': sorted(set(policy_files)),
        'artifacts': scanned,
        'note': 'Read-only firmware analysis only; zero device writes performed.',
    }


def verify_actual_uninstall(adb, package):
    """Strictly verify whether a package is ACTUALLY uninstalled for user 0 (installed=false).

    Never conflates disabled (`enabled=3`), suspended (`suspended=true`), or contained
    packages with actual uninstallation. Directly catches Canta false-success reports.
    """
    if package not in ALLOWED:
        raise ValueError('Package outside reviewed list')
    device = adb.identity()
    dump = adb.run('shell', 'dumpsys', 'package', package)
    rows = re.findall(r'^[ \t]*User 0:[ \t]+([^ \t\r\n][^\r\n]*)', dump, re.M)
    if len(rows) != 1:
        raise RuntimeError('Missing or ambiguous User 0 package record')
    row = rows[0]
    installed = re.findall(r'\binstalled=(true|false)\b', row)
    enabled = re.findall(r'\benabled=([0-4])\b', row)
    hidden = re.findall(r'\bhidden=(true|false)\b', row)
    suspended = re.findall(r'\bsuspended=(true|false)\b', row)
    if len(installed) != 1 or len(enabled) != 1 or len(hidden) != 1 or len(suspended) != 1:
        raise RuntimeError('Incomplete or ambiguous User 0 state fields')
    is_installed = installed[0] == 'true'
    en = int(enabled[0])
    is_hidden = hidden[0] == 'true'
    is_suspended = suspended[0] == 'true'
    if not is_installed:
        status = 'actual_user0_uninstalled'
    elif is_hidden:
        status = 'hidden_not_uninstalled'
    elif en in (2, 3, 4):
        status = 'disabled_not_uninstalled'
    elif is_suspended:
        status = 'suspended_not_uninstalled'
    else:
        status = 'installed_active'
    if adb.identity() != device:
        raise RuntimeError('Device changed')
    return {
        'device': device,
        'package': package,
        'actual_user0_uninstalled': not is_installed,
        'status': status,
        'installed': is_installed,
        'enabled': en,
        'hidden': is_hidden,
        'suspended': is_suspended,
        'note': (
            'Confirmed uninstalled for user 0 (installed=false); factory APK remains on read-only partition.'
            if not is_installed
            else 'Package is STILL INSTALLED for user 0 (installed=true). Disabling, suspending, or hiding is not uninstallation.'
        ),
    }


def shizuku_canta_readiness(adb, packages=None):
    """Read-only check of Shizuku/Canta presence and current package install states."""
    device = adb.identity()
    targets = tuple(packages) if packages else RECOMMENDED
    for p in targets:
        if p not in ALLOWED:
            raise ValueError('Package outside reviewed list')
    raw_pkgs = adb.run('shell', 'pm', 'list', 'packages', '--user', '0')
    installed_set = set(re.findall(r'^package:([A-Za-z0-9_.]+)\s*$', raw_pkgs, re.M))
    shizuku_installed = [p for p in SHIZUKU_PACKAGES if p in installed_set]
    canta_installed = [p for p in CANTA_PACKAGES if p in installed_set]
    states = {p: verify_actual_uninstall(adb, p) for p in targets}
    if adb.identity() != device:
        raise RuntimeError('Device changed')
    return {
        'device': device,
        'shizuku_installed': shizuku_installed,
        'canta_installed': canta_installed,
        'mechanism': (
            'Canta uses Shizuku (UID 2000 shell) to invoke IPackageInstaller.uninstall('
            'packageName, DELETE_SYSTEM_APP=0x4, intentSender) over Binder IPC instead of '
            'PackageManagerShellCommand. Run audit_framework_gate first to determine whether '
            'TCL blocks deletion in the shell wrapper or inside the system server.'
        ),
        'packages': states,
        'note': 'Read-only check; verify any Canta uninstall attempt with verify_actual_uninstall.',
    }


def customization_feasibility(adb):
    """Read-only exact-device audit of bootloader, verified boot, Treble/DSU, and OEM update support."""
    device = adb.identity()
    prop_keys = (
        'ro.build.type',
        'ro.build.tags',
        'ro.board.platform',
        'ro.hardware',
        'ro.boot.verifiedbootstate',
        'ro.boot.flash.locked',
        'ro.boot.vbmeta.device_state',
        'ro.oem_unlock_supported',
        'sys.oem_unlock_allowed',
        'ro.boot.dynamic_partitions',
        'ro.build.ab_update',
        'ro.boot.slot_suffix',
        'ro.treble.enabled',
        'ro.vndk.version',
    )
    props = {k: (_safe_shell(adb, 'getprop', k) or '').strip() for k in prop_keys}
    dynsystem_path = (_safe_shell(adb, 'pm', 'path', 'com.android.dynsystem') or '').strip()
    updated_system_apps = []
    for p in sorted(ALLOWED):
        dump = _safe_shell(adb, 'dumpsys', 'package', p) or ''
        if re.search(r'\bUPDATED_SYSTEM_APP\b', dump):
            updated_system_apps.append(p)
    if adb.identity() != device:
        raise RuntimeError('Device changed')
    locked = props['ro.boot.flash.locked'] == '1' or props['ro.boot.vbmeta.device_state'] == 'locked'
    return {
        'device': device,
        'properties': props,
        'bootloader_locked_reported': locked,
        'dsu_package_present': bool(dynsystem_path),
        'dsu_feasibility': (
            'DSU Loader (com.android.dynsystem) requires OEM-signed images on locked bootloaders; '
            'custom/unsigned GSIs require an unlocked bootloader.'
        ),
        'manufacturer_supported_mechanisms': {
            'pm_disable_user': 'Supported and confirmed on 8188X/8REI (disables app, not actual uninstallation).',
            'pm_uninstall_system_updates': {
                'supported_aosp_mechanism': True,
                'applicable_reviewed_packages': updated_system_apps,
                'note': 'Removes Play Store /data/app updates back to factory APK; not locally reversible without Play Store.',
            },
            'tcl_mobile_upgrade_gotu2': 'Official TCL stock firmware recovery tool (Mobile_Upgrade_S_Gotu2); restores stock signed firmware only, does not remove system APKs.',
            'device_owner_hide': 'Android Enterprise DevicePolicyManager.setApplicationHidden hides apps reversibly without uninstallation, but requires removing all Google accounts first.',
        },
        'customization_risks': [
            'No official TCL bootloader unlock program for 8188X; no verified public XDA/GitHub unlock/root guide for exact 8188X/8REI firmware.',
            'Bootloader unlocking typically forces a factory data wipe.',
            'Unlocking/rooting/vbmeta modification carries documented risks to Widevine L1 DRM, Play Integrity, and official TCL FOTA updates (exact impact depends on device/configuration).',
            'Remains strictly unexecuted without separate explicit owner authorization.',
        ],
        'note': 'Read-only customization feasibility audit; zero device writes performed.',
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=('gate', 'verify-uninstall', 'shizuku', 'feasibility'))
    p.add_argument('--adb', default='adb.exe')
    p.add_argument('--package', choices=sorted(ALLOWED))
    a = p.parse_args()
    adb = ADB(a.adb)
    if a.action == 'gate':
        res = audit_framework_gate(adb)
    elif a.action == 'verify-uninstall':
        if not a.package:
            p.error('--package required for verify-uninstall')
        res = verify_actual_uninstall(adb, a.package)
    elif a.action == 'shizuku':
        res = shizuku_canta_readiness(adb, [a.package] if a.package else None)
    else:
        res = customization_feasibility(adb)
    print(json.dumps(res, indent=2))


if __name__ == '__main__':
    main()
