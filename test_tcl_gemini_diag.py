#!/usr/bin/env python3
"""Unit tests for tcl_gemini_diag.py (mocked ADB, zero hardware mutation)."""

import unittest
from typing import Dict, Sequence

import tcl_gemini_diag as diag


MOCK_DEXOPT = """
Dexopt state:
  [com.openai.chatgpt]
    path: /data/app/~~abc==/com.openai.chatgpt-123==/base.apk
      arm64: [status=verify] [reason=install] [primary-abi]
  [com.google.android.youtube]
    path: /data/app/~~def==/com.google.android.youtube-456==/base.apk
      arm64: [status=speed-profile] [reason=bg-dexopt] [primary-abi]
  [com.fastemulator.gba]
    path: /data/app/~~ghi==/com.fastemulator.gba-789==/base.apk
      arm64: [status=quicken] [reason=first-boot] [primary-abi]
"""

MOCK_DUMPSYS_TTVS = """
Packages:
  Package [com.tcl.ttvs] (1234567):
    versionName=10.50.09
    codePath=/system/priv-app/TCSCore
    sharedUser=SharedUserSetting{abcdef android.uid.system/1000}
    User 0: ceDataInode=12345 installed=true hidden=false suspended=false enabled=0
    requested permissions:
      android.permission.INTERNET
      android.permission.ACCESS_NETWORK_STATE
    Service: com.tcl.ttvs/com.tcl.ttvs.UpdateService
"""

MOCK_DUMPSYS_BOOSTER = """
Packages:
  Package [com.tct.onetouchbooster] (7654321):
    versionName=5.1.2
    codePath=/product/app/OneTouchBooster
    User 0: ceDataInode=54321 installed=true hidden=false suspended=false enabled=0
    requested permissions:
      android.permission.PACKAGE_USAGE_STATS
      android.permission.RECEIVE_BOOT_COMPLETED
    Service: com.tct.onetouchbooster/com.tct.onetouchbooster.BoostService
"""


class FakeAdb:
    def __init__(self, responses: Dict[str, diag.AdbResult]):
        self.responses = responses
        self.calls = []

    def __call__(self, args: Sequence[str]) -> diag.AdbResult:
        cmd_str = " ".join(args)
        self.calls.append(cmd_str)
        # Ensure strictly read-only: forbid any mutating command
        forbidden = ("disable-user", "uninstall", "cmd package compile", "settings put", "echo ", "--latency-clear", "--timestats -clear")
        for token in forbidden:
            if token in cmd_str:
                raise AssertionError(f"Mutating ADB command invoked: {cmd_str}")
        if cmd_str in self.responses:
            return self.responses[cmd_str]
        return diag.AdbResult(1, "", f"not mocked: {cmd_str}")


def make_valid_responses() -> Dict[str, diag.AdbResult]:
    return {
        "shell getprop ro.product.model": diag.AdbResult(0, "8188X\n", ""),
        "shell getprop ro.build.version.release": diag.AdbResult(0, "14\n", ""),
        "shell getprop ro.build.display.id": diag.AdbResult(0, "8REI\n", ""),
        "shell getprop ro.build.fingerprint": diag.AdbResult(0, "TCL/8188X2_CA/Venus_WF_NA_OM:14/UP1A.231005.007/8REI:user/release-keys\n", ""),
        "shell am get-current-user": diag.AdbResult(0, "0\n", ""),
        "shell dumpsys package dexopt": diag.AdbResult(0, MOCK_DEXOPT, ""),
        "shell dumpsys package com.tcl.ttvs": diag.AdbResult(0, MOCK_DUMPSYS_TTVS, ""),
        "shell dumpsys package com.tct.onetouchbooster": diag.AdbResult(0, MOCK_DUMPSYS_BOOSTER, ""),
        "shell ls /sys/devices/system/cpu/cpufreq 2>/dev/null": diag.AdbResult(0, "policy0\npolicy6\n", ""),
        "shell cat /sys/devices/system/cpu/cpufreq/policy0/scaling_governor 2>/dev/null": diag.AdbResult(0, "schedutil\n", ""),
        "shell cat /sys/devices/system/cpu/cpufreq/policy0/scaling_available_governors 2>/dev/null": diag.AdbResult(0, "schedutil performance powersave\n", ""),
        "shell cat /sys/devices/system/cpu/cpufreq/policy6/scaling_governor 2>/dev/null": diag.AdbResult(0, "schedutil\n", ""),
        "shell ls /sys/class/devfreq 2>/dev/null": diag.AdbResult(0, "13040000.mali\nmtk-dvfsrc-devfreq\n", ""),
        "shell cat /proc/gpufreq/gpufreq_opp_dump 2>/dev/null": diag.AdbResult(1, "", "Permission denied"),
        "shell ls /sys/kernel/ged/hal 2>/dev/null": diag.AdbResult(1, "", "Permission denied"),
        "shell head -n 1 /sys/class/thermal/thermal_zone*/type 2>/dev/null": diag.AdbResult(0, "mtktscpu\nmtktsgpu\n", ""),
    }


class TestTclGeminiDiag(unittest.TestCase):
    def test_identity_gate_pass(self):
        adb = FakeAdb(make_valid_responses())
        ident = diag.check_device_identity(adb)
        self.assertTrue(ident.gate_passed)
        self.assertEqual(ident.gate_errors, [])

    def test_identity_gate_rejects_wrong_firmware(self):
        resp = make_valid_responses()
        resp["shell getprop ro.build.display.id"] = diag.AdbResult(0, "9XYZ\n", "")
        resp["shell getprop ro.build.fingerprint"] = diag.AdbResult(0, "TCL/8188X:14/9XYZ\n", "")
        adb = FakeAdb(resp)
        report = diag.run_full_diagnostics(adb)
        self.assertTrue(report["aborted"])
        self.assertIn("firmware_mismatch", report["identity"]["gate_errors"][0])

    def test_identity_gate_rejects_secondary_user(self):
        resp = make_valid_responses()
        resp["shell am get-current-user"] = diag.AdbResult(0, "10\n", "")
        adb = FakeAdb(resp)
        ident = diag.check_device_identity(adb)
        self.assertFalse(ident.gate_passed)
        self.assertTrue(any("user_mismatch" in e for e in ident.gate_errors))

    def test_art_dexopt_parser_and_dry_run_candidates(self):
        entries = diag.parse_dexopt_dump(MOCK_DEXOPT)
        self.assertEqual(len(entries), 3)
        by_pkg = {e.package: e for e in entries}
        self.assertTrue(by_pkg["com.openai.chatgpt"].needs_profile_compile)
        self.assertFalse(by_pkg["com.google.android.youtube"].needs_profile_compile)
        self.assertTrue(by_pkg["com.fastemulator.gba"].needs_profile_compile)

    def test_art_collector_filters_and_generates_dry_run_only(self):
        adb = FakeAdb(make_valid_responses())
        art = diag.collect_art_status(adb, target_packages=("com.openai.chatgpt", "com.google.android.youtube"))
        self.assertTrue(art["ok"])
        self.assertEqual(art["count"], 2)
        self.assertEqual(art["profile_compile_candidates"], ["com.openai.chatgpt"])
        self.assertEqual(
            art["dry_run_commands"],
            ["adb shell cmd package compile -m speed-profile com.openai.chatgpt"],
        )

    def test_manufacturer_dependency_parser_ttvs_protected(self):
        info = diag.parse_dumpsys_package("com.tcl.ttvs", MOCK_DUMPSYS_TTVS)
        self.assertTrue(info.installed)
        self.assertEqual(info.enabled_state, "DEFAULT")
        self.assertEqual(info.shared_user_id, "android.uid.system")
        self.assertEqual(info.uad_ng_classification, "protected_do_not_disable")
        self.assertIn("com.tcl.ttvs/com.tcl.ttvs.UpdateService", info.declared_services)

    def test_manufacturer_dependency_parser_missing_package(self):
        info = diag.parse_dumpsys_package("com.tct.aio", "Unable to find package: com.tct.aio")
        self.assertFalse(info.installed)
        self.assertEqual(info.enabled_state, "not_installed")

    def test_mediatek_gpu_cpu_handles_permission_denied_gracefully(self):
        adb = FakeAdb(make_valid_responses())
        caps = diag.collect_mediatek_gpu_cpu_capabilities(adb)
        self.assertTrue(caps["cpu_policies"]["readable"])
        self.assertIn("13040000.mali", caps["devfreq_nodes"]["value"])
        self.assertFalse(caps["mtk_gpufreq_opp"]["readable"])
        self.assertFalse(caps["mtk_ged_hal"]["readable"])

    def test_full_diagnostics_read_only_end_to_end(self):
        adb = FakeAdb(make_valid_responses())
        report = diag.run_full_diagnostics(
            adb,
            art_packages=("com.openai.chatgpt", "com.google.android.youtube"),
            tcl_packages=("com.tcl.ttvs", "com.tct.onetouchbooster"),
        )
        self.assertFalse(report["aborted"])
        self.assertTrue(report["read_only"])
        self.assertEqual(len(report["manufacturer_dependencies"]), 2)
        self.assertEqual(report["art_compilation"]["status_histogram"]["verify"], 1)
        self.assertEqual(report["art_compilation"]["status_histogram"]["speed-profile"], 1)


if __name__ == "__main__":
    unittest.main()
