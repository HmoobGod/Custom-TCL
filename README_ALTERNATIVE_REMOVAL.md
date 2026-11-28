# Custom-TCL — Alternative App Removal & Firmware Gate Analysis (R2)

**Target device:** TCL Tab 8 Gen 2 (`8188X`, board `Venus_WF_NA_OM`), MediaTek `MT8786V/N` (Helio G80 family), Android 14, firmware `8REI` (`TCL/8188X2_CA/Venus_WF_NA_OM:14/UP1A.231005.007/8REI:user/release-keys`), 4 GB RAM / 128 GB storage.

**Base checkpoint:** `29ca63e09490d55dd2e24c9031acecb8f96964bb` (`chatgpt/r9-firmware-fix`)
**Branch:** `antigravity/alternative-removal`
**Independent review addressed:** ChatGPT review `1oNYKb3hY-49Klrn_6bvmxEGb5KfgwAhw`

> **Principle:** Disabling (`pm disable-user`), suspending (`pm suspend`), hiding (`DevicePolicyManager.setApplicationHidden`), or background app-op containment are **NOT actual uninstallation** (`installed=false`). This revision prioritizes read-only firmware gate attribution to determine whether legitimate actual user-0 uninstallation is possible via Shizuku + Canta Binder IPC, while fixing every containment recovery defect identified in ChatGPT's independent review.

---

## 1. Confirmed Restriction & Exact Gate-Location Methodology

- **Confirmed live refusal on `8188X` / `8REI`:**
  `pm uninstall -k --user 0 --versionCode 142891 com.google.android.apps.books` → exit `1`:
  `User version can not delete system package [com.google.android.apps.books]`
  *(Other factory candidates have not yet been live-tested for `pm uninstall` on `8188X` / `8REI`.)*
- **Why gate location determines whether Shizuku + Canta can achieve actual uninstallation:**
  - Standard ADB frontends (UAD-NG, ADB AppControl) invoke `pm uninstall --user 0` → `PackageManagerShellCommand.runUninstall()` → `IPackageInstaller.uninstall()` → `PackageInstallerService` / `DeletePackageHelper`.
  - **Shizuku + Canta** (`samolego/Canta`, `PackageOperations.kt`) does **not** run `pm uninstall`; it uses Shizuku (UID 2000 `shell`) to invoke Binder IPC `IPackageInstaller.uninstall(packageName, DELETE_SYSTEM_APP=0x4, intentSender)` directly.
  - **If** TCL's `"User version can not delete system package"` gate lives **only** in `PackageManagerShellCommand`, then Shizuku + Canta's direct Binder call is a legitimate, non-root path to **actual user-0 uninstallation (`installed=false`)**.
  - **If** TCL's gate lives in `PackageInstallerService`, `DeletePackageHelper`, or `PackageManagerService`, then Shizuku + Canta will hit the same system-server restriction (and Canta issues [#355](https://github.com/samolego/Canta/issues/355) / [#338](https://github.com/samolego/Canta/issues/338) document false "Success" UI reports unless `dumpsys package` readback is verified).
- **Read-only pure-Python gate locator ([`tcl_fw_audit.py`](tcl_fw_audit.py)):**
  - `audit_framework_gate(adb)` pulls world-readable `/system/framework/services.jar`, `/system/framework/oat/arm64/services.vdex`, `/system/framework/oat/arm64/services.odex`, and `/system/framework/framework.jar` into a temporary local directory (read-only, zero device writes), parses embedded DEX `string_ids` / `class_defs` / `const-string` bytecode in pure Python, and attributes the refusal marker to its exact `(class, method)`.
  - Also scans `/system/etc/permissions`, `/product/etc/permissions`, and `sysconfig` directories for OEM uninstall-protection XML files to determine scope.
  - `verify_actual_uninstall(adb, package)` independently checks `dumpsys package <pkg>` `User 0:` `installed=false` (never conflating `enabled=3`, `hidden=true`, or `suspended=true` with actual uninstallation).

---

## 2. Manufacturer-Supported Mechanisms & Exact-Device Customization Feasibility

- **Manufacturer-supported mechanisms audited by `customization_feasibility(adb)`:**
  - **`pm disable-user --user 0`:** Confirmed working on `8188X`/`8REI` (disables app, not actual uninstallation).
  - **`pm uninstall-system-updates <pkg>`:** Supported AOSP command for `UPDATED_SYSTEM_APP` packages (e.g., `com.google.android.apps.maps`) to reclaim `/data/app` update space back to the factory APK (not locally reversible without Play Store).
  - **TCL `Mobile_Upgrade_S_Gotu2`:** Official TCL stock recovery/flashing utility for signed stock firmware only; cannot strip system APKs.
  - **Android Enterprise Device Owner (`dpm set-device-owner` + `setApplicationHidden`):** Legitimate API, reversible hiding (not uninstallation), but requires removing all Google accounts first and adds managed-device notices.
- **Exact-device firmware customization (`8188X` / `MT8786V/N` / `8REI` — unexecuted):**
  - **DSU Loader (`com.android.dynsystem`):** Present on Android 14, but locked bootloaders only accept OEM-signed DSU images; custom/unsigned GSIs require an unlocked bootloader.
  - **Bootloader / root status:** No official TCL unlock program for `8188X`, and no verified public XDA/GitHub unlock/root guide exists for exact `8188X`/`8REI`. Bootloader unlocking typically forces a factory data wipe and carries documented risks to Widevine L1 DRM, Play Integrity, and official TCL FOTA updates (exact impact varies by configuration). Strictly unexecuted without separate explicit authorization.

---

## 3. Resolution of ChatGPT Independent Review Defects (`1oNYKb3hY-49Klrn_6bvmxEGb5KfgwAhw`)

Every concrete defect identified in ChatGPT's review has been corrected:
1. **Strict parsers (`tcl_contain.py`):** `_parse_user0_flags` now fails closed on missing or duplicate `suspended=`/`hidden=` flags; `_parse_appop_mode` now uses strict `re.fullmatch(op + r':\s*(allow|ignore)(?:;[^\r\n]*)?')` (matching `tcl_optimize.py`), rejecting UID overrides, `No operations.` guesses, and ambiguous output.
2. **Removed non-exact mutations (`tcl_contain.py`):** Removed `am force-stop` (irreversible alarm/job/stopped side effects) and dynamic `standby-bucket` writes.
3. **Exact transition revalidation & fail-closed suspend (`tcl_contain.py`):** Second `preview()` compares both `device` and `packages`; `apply()` revalidates `device` + complete expected `(pin, installed, enabled, suspended, appops)` before and after every write; removed broad-exception suspend fallback; `use_suspend` is opt-in (`False` by default).
4. **Explicit `planned` journal bounds & full restore verification (`tcl_contain.py`):** Schema `contain-2` records both `original` and `planned`; `restore()` refuses to overwrite external `enabled`, `suspended`, or `appops` edits before any write and verifies full final state across all recorded packages before archiving.
5. **Reciprocal journal guard (`tcl_optimize.py`):** `quick` and `nps` CLI operations now block when `TCL-contain-restore.json` is active.
6. **Accurate refusal wording (`tcl_remove.py`, `tcl_gui.py`):** Distinguishes confirmed Play Books refusal from untested candidates and directs to read-only `tcl_fw_audit.py` rather than conflating containment with removal.

---

## 4. Verification & Next Owner Steps

- **Automated tests:** `172` tests PASS under Linux Xvfb (`157` baseline tests untouched + `10` hardened containment tests in [`test_tcl_contain.py`](test_tcl_contain.py) + `5` firmware audit tests in [`test_tcl_fw_audit.py`](test_tcl_fw_audit.py)); `py_compile` PASS across all `.py` files.
- **Recommended owner read-only sequence (zero device writes):**
  1. Run **Firmware gate audit** (`python3 tcl_fw_audit.py gate --adb E:\ADB\adb.exe`) to determine empirically whether TCL's gate is `shell_command_only` (making Shizuku + Canta a viable actual-removal test) or `framework_service_wide`.
  2. Run **Customization audit** (`python3 tcl_fw_audit.py feasibility --adb E:\ADB\adb.exe`) and **Shizuku / Canta check**.
  3. If testing Shizuku + Canta after a `shell_command_only` finding, verify actual uninstallation with **Verify uninstall** (`installed=false`).
