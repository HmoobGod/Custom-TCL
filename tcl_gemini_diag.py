#!/usr/bin/env python3
"""
Custom-TCL — Gemini R2 Parallel Diagnostics & Discovery Module (Read-Only)

Implements:
1. Exact device/firmware/user identity gate (TCL 8188X / Android 14 / 8REI).
2. Android 14 ART Compilation-Status Collector (`dumpsys package dexopt` parser)
   for protected, user, and observation-only packages, plus opt-in dry-run
   plan generation for profile-guided compilation (`speed-profile`).
3. Manufacturer (TCL/TCT) Package Dependency & Service Diagnostics Collector
   (`dumpsys package <pkg>` parser extracting version, APK path, sharedUserId,
   requested permissions and visible service-name matches) for the 9 observation-only TCL packages (partial evidence only).
4. MediaTek MT8786V/N GPU & CPU Capability Discovery
   (read-only sysfs/proc/devfreq/ged/gpufreq/cpufreq/thermal-zone enumeration
   with strict permission-denied handling and zero writes).

Safeguards:
- Strictly READ-ONLY: executes zero mutating ADB commands (`pm disable-user`,
  `cmd package compile`, `settings put`, or sysfs writes are never invoked).
- Preserves all protected packages, thermal limits, and security boundaries.
- Does not embed private device serials or personal data in source.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass, asdict, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

EXPECTED_MODEL = "8188X"
EXPECTED_ANDROID_RELEASE = "14"
from tcl_ui import FIRMWARE

EXPECTED_FIRMWARE_TOKEN = "8REI"

OBSERVATION_TCL_PACKAGES: Tuple[str, ...] = (
    "com.tct.onetouchbooster",
    "com.tcl.ttvs",
    "com.tct.smart.nps",
    "com.tct.aio",
    "com.tcl.tclmsgproxy",
    "com.tct.smart.aota",
    "com.tcl.guard",
    "com.tct.systemservice",
    "com.tct.reducesar",
)

# Evidence-backed baseline classification from UAD-NG / community tracking.
# Status remains observation-only until live `dumpsys package` confirms
# zero critical dependencies on firmware 8REI.
UAD_NG_BASELINE: Dict[str, Dict[str, str]] = {
    "com.tct.onetouchbooster": {
        "classification": "experimental_candidate",
        "evidence": "Community TCL debloat list mentions package; exact 8REI function and dependencies unverified.",
    },
    "com.tcl.ttvs": {
        "classification": "protected_do_not_disable",
        "evidence": "Related TCL TV builds report update components; tablet role unverified. Protect pending exact firmware evidence.",
    },
    "com.tct.smart.nps": {
        "classification": "experimental_candidate",
        "evidence": "Listed in UAD-NG tracking issue #779; actual role and background activity on 8REI unverified.",
    },
    "com.tct.aio": {
        "classification": "unknown_inspect_first",
        "evidence": "All-in-one / OEM utility package; manifest & service bindings must be inspected on 8REI before any classification.",
    },
    "com.tcl.tclmsgproxy": {
        "classification": "unknown_inspect_first",
        "evidence": "TCL messaging/IPC proxy; inspect bound services and sharedUserId to ensure no system UI or notification breakage.",
    },
    "com.tct.smart.aota": {
        "classification": "protected_do_not_disable",
        "evidence": "Possible update client based on name; preserve until exact function verified.",
    },
    "com.tcl.guard": {
        "classification": "unknown_inspect_first",
        "evidence": "TCL Guard / security or background manager; verify it does not enforce essential security or break app notifications.",
    },
    "com.tct.systemservice": {
        "classification": "essential_do_not_disable",
        "evidence": "Possible core OEM service; preserve pending dependency evidence.",
    },
    "com.tct.reducesar": {
        "classification": "essential_do_not_disable",
        "evidence": "Possible RF/SAR service based on name; preserve for safety pending exact evidence.",
    },
}

PROTECTED_DEFAULT_PACKAGES: Tuple[str, ...] = (
    "com.openai.chatgpt",
    "com.google.android.youtube",
    "com.google.android.apps.youtube.music",
    "com.google.android.apps.youtube.kids",
    "com.google.android.gm",
    "com.google.android.apps.wellbeing",
    "com.android.vending",
    "com.google.android.gms",
)


@dataclass
class AdbResult:
    returncode: int
    stdout: str
    stderr: str


AdbRunner = Callable[[Sequence[str]], AdbResult]


def default_adb_runner(args: Sequence[str], adb_path: str = "adb", serial: Optional[str] = None) -> AdbResult:
    cmd = [adb_path]
    if serial:
        cmd.extend(["-s", serial])
    cmd.extend(args)
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    return AdbResult(proc.returncode, proc.stdout, proc.stderr)


@dataclass
class DeviceIdentity:
    model: str
    android_release: str
    build_display: str
    build_fingerprint: str
    user_id: str
    gate_passed: bool
    gate_errors: List[str] = field(default_factory=list)


def check_device_identity(runner: AdbRunner) -> DeviceIdentity:
    def getprop(prop: str) -> str:
        res = runner(["shell", "getprop", prop])
        return res.stdout.strip() if res.returncode == 0 else ""

    model = getprop("ro.product.model")
    release = getprop("ro.build.version.release")
    display = getprop("ro.build.display.id")
    fingerprint = getprop("ro.build.fingerprint")
    user_res = runner(["shell", "am", "get-current-user"])
    user_id = user_res.stdout.strip() if user_res.returncode == 0 else ""

    errors: List[str] = []
    if EXPECTED_MODEL != model:
        errors.append(f"model_mismatch: expected '{EXPECTED_MODEL}', got '{model}'")
    if release != EXPECTED_ANDROID_RELEASE:
        errors.append(f"android_release_mismatch: expected '{EXPECTED_ANDROID_RELEASE}', got '{release}'")
    if fingerprint != FIRMWARE:
        errors.append(
            "firmware_mismatch: exact R2 fingerprint required"
        )
    if user_id != "0":
        errors.append(f"user_mismatch: expected primary user '0', got '{user_id}'")

    return DeviceIdentity(
        model=model,
        android_release=release,
        build_display=display,
        build_fingerprint=fingerprint,
        user_id=user_id,
        gate_passed=(len(errors) == 0),
        gate_errors=errors,
    )


@dataclass
class ArtCompilationEntry:
    package: str
    abi: str
    status: str
    reason: str
    apk_path: str
    needs_profile_compile: bool


def parse_dexopt_dump(raw_output: str, target_packages: Optional[Sequence[str]] = None) -> List[ArtCompilationEntry]:
    """Parse `adb shell dumpsys package dexopt` output into structured ART entries."""
    target_set = set(target_packages) if target_packages is not None else None
    entries: List[ArtCompilationEntry] = []

    pkg_re = re.compile(r"^\s*\[([a-zA-Z0-9_.\-]+)\]\s*$")
    path_re = re.compile(r"^\s*path:\s*(.+?)\s*$")
    status_re = re.compile(
        r"^\s*([a-zA-Z0-9_\-]+):\s*\[status=([^\]]+)\]\s*\[reason=([^\]]+)\]"
    )

    current_pkg: Optional[str] = None
    current_path: str = ""

    for line in raw_output.splitlines():
        m_pkg = pkg_re.match(line)
        if m_pkg:
            current_pkg = m_pkg.group(1)
            current_path = ""
            continue
        if current_pkg is None:
            continue
        if target_set is not None and current_pkg not in target_set:
            continue

        m_path = path_re.match(line)
        if m_path:
            current_path = m_path.group(1)
            continue

        m_stat = status_re.match(line)
        if m_stat:
            abi = m_stat.group(1)
            status = m_stat.group(2).strip()
            reason = m_stat.group(3).strip()
            needs_compile = status in {"verify", "quicken", "extract", "run-from-apk"}
            entries.append(
                ArtCompilationEntry(
                    package=current_pkg,
                    abi=abi,
                    status=status,
                    reason=reason,
                    apk_path=current_path,
                    needs_profile_compile=needs_compile,
                )
            )

    return entries


def collect_art_status(
    runner: AdbRunner, target_packages: Optional[Sequence[str]] = None
) -> Dict[str, object]:
    res = runner(["shell", "dumpsys", "package", "dexopt"])
    if res.returncode != 0:
        return {"ok": False, "error": res.stderr.strip() or "dumpsys package dexopt failed", "entries": []}
    entries = parse_dexopt_dump(res.stdout, target_packages=target_packages)
    summary: Dict[str, int] = {}
    candidates: List[str] = []
    for e in entries:
        summary[e.status] = summary.get(e.status, 0) + 1
        if e.needs_profile_compile and e.package not in candidates:
            candidates.append(e.package)
    return {
        "ok": bool(entries),
        "error": None if entries else "No matching recognized ART entries; status unavailable",
        "count": len(entries),
        "status_histogram": summary,
        "profile_compile_candidates": candidates,
        "dry_run_commands": [
            f"adb shell cmd package compile -m speed-profile {pkg}" for pkg in candidates
        ],
        "entries": [asdict(e) for e in entries],
    }


@dataclass
class PackageDependencyInfo:
    package: str
    installed: Optional[bool]
    enabled_state: str
    version_name: str
    code_path: str
    shared_user_id: str
    uses_libraries: List[str]
    requested_permissions: List[str]
    declared_services: List[str]
    uad_ng_classification: str
    uad_ng_evidence: str


def parse_dumpsys_package(pkg: str, raw_output: str) -> PackageDependencyInfo:
    baseline = UAD_NG_BASELINE.get(
        pkg,
        {"classification": "unknown_inspect_first", "evidence": "No baseline entry."},
    )
    if not raw_output.strip() or f"Unable to find package: {pkg}" in raw_output:
        return PackageDependencyInfo(
            package=pkg,
            installed=False if f"Unable to find package: {pkg}" in raw_output else None,
            enabled_state="not_installed" if f"Unable to find package: {pkg}" in raw_output else "unknown",
            version_name="",
            code_path="",
            shared_user_id="",
            uses_libraries=[],
            requested_permissions=[],
            declared_services=[],
            uad_ng_classification=baseline["classification"],
            uad_ng_evidence=baseline["evidence"],
        )

    version_m = re.search(r"versionName=([^\s]+)", raw_output)
    code_m = re.search(r"codePath=([^\s]+)", raw_output)
    shared_m = re.search(r"sharedUser=SharedUserSetting\{[^\s]+\s+([^/\}]+)", raw_output)
    rows = re.findall(r"^[ \t]*User 0:[ \t]+([^ \t\r\n][^\r\n]*)", raw_output, re.M)
    row = rows[0] if len(rows) == 1 else ""
    installed_m = re.search(r"\binstalled=(true|false)\b", row)
    enabled_m = re.search(r"\benabled=([0-4])\b", row)

    enabled_map = {
        "0": "DEFAULT",
        "1": "ENABLED",
        "2": "DISABLED",
        "3": "DISABLED_USER",
        "4": "DISABLED_UNTIL_USED",
    }
    enabled_state = enabled_map.get(enabled_m.group(1), f"CODE_{enabled_m.group(1)}") if enabled_m else "unknown"

    uses_libs = re.findall(r"^\s+usesLibraries:\s*(.+)$", raw_output, re.MULTILINE)
    req_perms: List[str] = []
    in_req = False
    for line in raw_output.splitlines():
        if "requested permissions:" in line:
            in_req = True
            continue
        if in_req:
            if re.match(r"^\s{6,}[a-zA-Z0-9_.\-]+", line):
                perm = line.strip().split(":")[0]
                if perm not in req_perms:
                    req_perms.append(perm)
            elif line.strip() and not line.startswith("      "):
                in_req = False

    services = sorted(set(re.findall(rf"{re.escape(pkg)}/[A-Za-z0-9_.$]+Service[A-Za-z0-9_.$]*", raw_output)))

    return PackageDependencyInfo(
        package=pkg,
        installed=(installed_m.group(1) == "true") if installed_m else None,
        enabled_state=enabled_state,
        version_name=version_m.group(1) if version_m else "",
        code_path=code_m.group(1) if code_m else "",
        shared_user_id=shared_m.group(1) if shared_m else "",
        uses_libraries=uses_libs,
        requested_permissions=req_perms,
        declared_services=services,
        uad_ng_classification=baseline["classification"],
        uad_ng_evidence=baseline["evidence"],
    )


def collect_manufacturer_dependencies(
    runner: AdbRunner, packages: Sequence[str] = OBSERVATION_TCL_PACKAGES
) -> List[Dict[str, object]]:
    if any(pkg not in OBSERVATION_TCL_PACKAGES for pkg in packages):
        raise ValueError("Unreviewed manufacturer package")
    results: List[Dict[str, object]] = []
    for pkg in packages:
        res = runner(["shell", "dumpsys", "package", pkg])
        info = parse_dumpsys_package(pkg, res.stdout if res.returncode == 0 else "")
        results.append(dict(asdict(info), probe_ok=res.returncode == 0))
    return results


def collect_mediatek_gpu_cpu_capabilities(runner: AdbRunner) -> Dict[str, object]:
    """Read-only discovery of MediaTek MT8786V/N CPU/GPU/devfreq/thermal interfaces."""
    probes = {
        "cpu_policies": "ls /sys/devices/system/cpu/cpufreq 2>/dev/null",
        "cpu0_governor": "cat /sys/devices/system/cpu/cpufreq/policy0/scaling_governor 2>/dev/null",
        "cpu0_avail_govs": "cat /sys/devices/system/cpu/cpufreq/policy0/scaling_available_governors 2>/dev/null",
        "cpu6_governor": "cat /sys/devices/system/cpu/cpufreq/policy6/scaling_governor 2>/dev/null",
        "devfreq_nodes": "ls /sys/class/devfreq 2>/dev/null",
        "mtk_gpufreq_opp": "cat /proc/gpufreq/gpufreq_opp_dump 2>/dev/null",
        "mtk_ged_hal": "ls /sys/kernel/ged/hal 2>/dev/null",
        "thermal_zones": "head -n 1 /sys/class/thermal/thermal_zone*/type 2>/dev/null",
        "display_refresh_metadata": "dumpsys display | grep -i -E 'mRefreshRate|renderFrameRate' | head -n 10",
    }
    discovered: Dict[str, object] = {}
    for key, shell_cmd in probes.items():
        res = runner(["shell", shell_cmd])
        out = res.stdout.strip()
        if res.returncode == 0 and out:
            discovered[key] = {"readable": True, "value": out.splitlines()}
        else:
            discovered[key] = {"readable": False, "value": []}
    # Enumerate actual policy IDs, not an assumed MTK cluster topology.
    policies = {}
    for name in " ".join(discovered["cpu_policies"]["value"]).split():
        if not re.fullmatch(r"policy[0-9]{1,3}", name):
            continue
        fields = {}
        for key in ("scaling_governor", "scaling_available_governors", "related_cpus"):
            result = runner(["shell", "cat", "/sys/devices/system/cpu/cpufreq/" + name + "/" + key])
            fields[key] = result.stdout.strip() if result.returncode == 0 and result.stdout.strip() else None
        policies[name] = fields
    discovered["policy_details"] = policies
    nodes = {}
    for name in " ".join(discovered["devfreq_nodes"]["value"]).split():
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}", name) or ".." in name:
            continue
        fields = {}
        for key in ("governor", "available_frequencies", "cur_freq", "min_freq", "max_freq"):
            result = runner(["shell", "cat", "/sys/class/devfreq/" + name + "/" + key])
            fields[key] = result.stdout.strip() if result.returncode == 0 and result.stdout.strip() else None
        nodes[name] = {"fields_reported": fields, "hint": "possible_gpu" if "mali" in name.lower() or "gpu" in name.lower() else "unclassified"}
    discovered["devfreq_details"] = nodes
    return discovered


def run_full_diagnostics(
    runner: AdbRunner,
    art_packages: Optional[Sequence[str]] = PROTECTED_DEFAULT_PACKAGES,
    tcl_packages: Sequence[str] = OBSERVATION_TCL_PACKAGES,
) -> Dict[str, object]:
    identity = check_device_identity(runner)
    report: Dict[str, object] = {
        "schema_version": "gemini-r2-diag-1.0",
        "read_only": True,
        "identity": asdict(identity),
    }
    if not identity.gate_passed:
        report["aborted"] = True
        report["reason"] = "Device identity gate failed; no diagnostics collected."
        return report

    report["aborted"] = False
    report["art_compilation"] = collect_art_status(
        runner, target_packages=art_packages
    )
    report["manufacturer_dependencies"] = collect_manufacturer_dependencies(
        runner, packages=tcl_packages
    )
    report["mediatek_gpu_cpu_discovery"] = collect_mediatek_gpu_cpu_capabilities(runner)
    if check_device_identity(runner) != identity:
        return {"schema_version": "gemini-r2-diag-1.0", "read_only": True, "aborted": True, "reason": "Device identity changed during collection"}
    return report


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Custom-TCL Gemini R2 Read-Only ART, Manufacturer Dependency & MediaTek GPU/CPU Diagnostics"
    )
    parser.add_argument("--adb", default="adb", help="Path to adb executable")
    parser.add_argument("--serial", default=None, help="Optional ADB device serial")
    parser.add_argument("--all-art", action="store_true", help="Inspect ART status for all packages")
    parser.add_argument("--output", default=None, help="Optional JSON output file path")
    args = parser.parse_args(argv)

    devices = default_adb_runner(["devices"], adb_path=args.adb)
    serials = [line.split()[0] for line in devices.stdout.splitlines() if re.fullmatch(r"\S+\s+device\s*", line)]
    if devices.returncode != 0 or (args.serial not in serials if args.serial else len(serials) != 1):
        parser.error("Select exactly one authorized ADB device")
    serial = args.serial or serials[0]
    runner: AdbRunner = lambda cmd: default_adb_runner(cmd, adb_path=args.adb, serial=serial)
    report = run_full_diagnostics(
        runner,
        art_packages=None if args.all_art else PROTECTED_DEFAULT_PACKAGES,
    )
    rendered = json.dumps(report, indent=2)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as fh:
            fh.write(rendered + "\n")
    else:
        print(rendered)
    return 0 if not report.get("aborted") else 2


if __name__ == "__main__":
    sys.exit(main())
