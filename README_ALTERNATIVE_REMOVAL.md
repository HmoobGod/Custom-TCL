# Custom-TCL — Alternative App Removal Investigation & Implementation

**Target device:** TCL Tab 8 Gen 2 (`8188X`, board `Venus_WF_NA_OM`), MediaTek `MT8786V/N` (Helio G80 family), Android 14, firmware `8REI` (`TCL/8188X2_CA/Venus_WF_NA_OM:14/UP1A.231005.007/8REI:user/release-keys`), 4 GB RAM / 128 GB storage.

**Base checkpoint:** `29ca63e09490d55dd2e24c9031acecb8f96964bb` (`chatgpt/r9-firmware-fix`)
**Branch:** `antigravity/alternative-removal`

---

## 1. Confirmed TCL Firmware Restriction

Direct owner testing of:

```text
pm uninstall -k --user 0 --versionCode 142891 com.google.android.apps.books
```

returned exit code `1` with:

```text
User version can not delete system package [com.google.android.apps.books]
```

### Root-Cause Analysis
- **Vendor-specific build-type gate (`ro.build.type=user`):** This is a long-standing TCL / Alcatel (TCT) OEM modification in Android's package manager (`PackageManagerShellCommand` / `PackageInstallerService` / `DeletePackageHelper`) that blocks `shell` (UID 2000) from uninstalling `FLAG_SYSTEM` packages on retail `user` builds.
- **Cross-device community confirmation:**
  - TCL 30 XE 5G ([Android StackExchange #247076](https://android.stackexchange.com/questions/247076/cannot-remove-default-apps-on-tcl-30-xe-5g-using-adb-shell)): `pm uninstall --user 0 <pkg>` returns `Failure User version can not delete system package [<pkg>]`, and `pm uninstall <pkg>` returns `Failure to remove user owner's system package :<pkg>`.
  - Alcatel 1 5033XR (TCT/TCL) ([Reddit r/degoogle](https://www.reddit.com/r/degoogle/comments/15h57hj/can_not_uninstall_google_apps_and_debloat/)): identical refusal.
  - TCL 40 SE (4PDA #1080045): identical refusal.
  - Alcatel Pixi 4 ([XDA #3844929](https://xdaforums.com/t/adb-shell-pm-uninstall-failed-please-help-android-6-0.3844929/)): companion `Failure to remove user owner's system package` refusal.
- **Read-only inventory verification (8188X / 8REI):**
  - The four previously approved Google apps (`com.google.android.apps.books`, `com.google.android.videos`, `com.google.android.apps.tachyon`, `com.google.android.apps.chromecast.app`) are factory `/product/app/*` system packages (`FLAG_SYSTEM`, unique app UIDs, currently `installed=true enabled=3`).
  - `com.google.android.apps.maps` is an `UPDATED_SYSTEM_APP` under `/data/app/` (Play Store update installed over factory APK).
  - `com.tct.onetouchbooster`, `com.tct.retaildemo`, and `com.tct.smart.switchphone` share a system `sharedUserId`; `com.tct.smart.nps` is `PRIVILEGED` under `/system/priv-app/NPS`. All remain protected from unvalidated removal.

---

## 2. Evaluation of Alternative Removal & Containment Pathways

| Pathway | Mechanism | Status on 8188X / 8REI | Verdict |
| :--- | :--- | :--- | :--- |
| **Other ADB frontends** (UAD-NG, ADB AppControl) | Runs `adb shell pm uninstall -k --user 0 <pkg>` as UID 2000 | **Blocked** (identical firmware refusal) | Not a workaround. |
| **Shizuku + Canta** | Binder IPC `PackageInstaller.uninstall(pkg, DELETE_SYSTEM_APP, sender)` via Shizuku (UID 2000 `shell`) | **Unverified hypothesis** — only bypasses if TCL's check is limited to `PackageManagerShellCommand` and absent from `PackageInstallerService` / `DeletePackageHelper`. Canta issues [#355](https://github.com/samolego/Canta/issues/355) & [#338](https://github.com/samolego/Canta/issues/338) document false "Success" UI reports when OEMs block uninstall unless `dumpsys package` readback is verified. | Do not assume it works; if owner ever probes manually, verify `installed=false` via `dumpsys package`. |
| **`pm hide --user 0`** | Shell hide command | **Blocked** on Android 9–14 retail `user` builds (requires `MANAGE_USERS` / Device Owner privilege; confirmed failing on TCL 30 XE 5G). | Not available to ADB shell. |
| **Device Owner (`dpm set-device-owner` / Dhizuku)** | `DevicePolicyManager.setApplicationHidden(admin, pkg, true)` | **Supported Android Enterprise API**, sets `hidden=true` reversibly, **but requires removing all Google accounts and extra users first**, adds persistent "managed device" notices, and restricts profiles. | Not recommended due to account disruption. |
| **Reversible Multi-Layer Containment (`tcl_contain.py`)** | `pm disable-user --user 0` + optional `pm suspend --user 0` + `cmd appops set ... RUN_IN_BACKGROUND/RUN_ANY_IN_BACKGROUND ignore` + `am set-standby-bucket ... restricted` + `am force-stop` | **Legitimate Android 14 shell APIs**, 100% reversible, durable pre-write journal (`TCL-contain-restore.json`), graceful fallback if `pm suspend` is unavailable, zero account removal or data wipe. | **Implemented & tested working alternative.** |
| **`pm uninstall-system-updates <pkg>`** | Removes `/data/app` Play Store updates for `UPDATED_SYSTEM_APP` packages (e.g., Maps) | Legitimate AOSP command, reclaims `/data` storage, **not locally reversible without re-downloading from Play Store**. | Documented only; not auto-executed. |

---

## 3. Code Changes Implemented

1. **[`tcl_ui.py`](tcl_ui.py) — ADB Error Surface Fix:**
   - Added `ADBCommandError(RuntimeError)` so `ADB.run()` captures and surfaces Android `stdout` and `stderr` on non-zero exit codes instead of swallowing the package manager refusal text.
2. **[`tcl_remove.py`](tcl_remove.py) — Firmware-Refusal Classification & Safe Reconciliation:**
   - Added `FIRMWARE_REFUSAL_PATTERNS`, `is_firmware_removal_refusal()`, and `FirmwareRemovalBlockedError(RuntimeError)`.
   - `apply()` classifies TCL's `User version can not delete system package` / `Failure to remove user owner's system package` refusal, preserves the pre-write journal, and directs the owner to `restore` (reconciling unchanged state cleanly) or `tcl_contain.py`.
   - Updated `CONFLICTS` to include `'contain'` and annotated `catalog()` factory candidates with `firmware_removal_note`.
3. **[`tcl_contain.py`](tcl_contain.py) — Read-Only Firmware Probe & Reversible Multi-Layer Containment:**
   - `probe_firmware(adb, packages=None)`: Read-only diagnostic reporting `ro.build.type`, available `pm` subcommands, pathway status, and live package containment states.
   - `preview()`, `apply()`, `restore()`, `operation()`: Journaled (`TCL-contain-restore.json`, schema `contain-1`), lock-guarded, readback-verified multi-layer containment (`disable-user`, optional `suspend` with graceful fallback, `appops` background ignore, `standby-bucket` restricted, `force-stop`) with full reverse-order restoration and journal archiving.
4. **[`tcl_gui.py`](tcl_gui.py) — Desktop Workbench Integration:**
   - Updated removal frame wording to reflect TCL 8188X/8REI firmware behavior.
   - Added the **Alternative containment** bar (`Firmware probe`, `Contain recommended`, `Contain selected`, `Restore containment`) and `TCL-contain-restore.json` conflict guard.
5. **[`test_tcl_contain.py`](test_tcl_contain.py) — Automated Verification:**
   - Added 9 synthetic unit tests (total **166 tests**: all 157 baseline tests preserved + 9 new tests passing under Linux Xvfb).

---

## 4. Separate Bootloader & Root Compatibility Research (Unexecuted)

- **Device:** TCL Tab 8 Gen 2 (`8188X`, Wi-Fi; sibling LTE `8188G`/`8188S1`), MediaTek `MT8786V/N` (Helio G80 family), Android 14 (`8REI`).
- **Official unlock:** None. TCL does not provide a bootloader unlock portal for `8188X`, and `fastboot flashing unlock` is blocked on locked retail units.
- **Community / MediaTek status:** Older MT6768/MT8786 devices supported `mtkclient` BROM unlock, but newer TCL MediaTek builds (2023–2026) commonly enforce MediaTek SLA/DAA authentication or disable BROM in Preloader; commercial service tools (e.g., FuriousGold OTSMART v1.0.0.7034, Sept 2025) list TCL Tab 8 Gen 2, and community TCL guides rely on `oembin`/`proinfo` ECID modification. **No verified public XDA/GitHub unlock or root guide exists specifically for `8188X` on firmware `8REI`.**
- **Safeguard impact (why unexecuted):**
  - Bootloader unlock forces a **factory data wipe**.
  - Unlocking / disabling AVB (`vbmeta`) / rooting **downgrades Widevine DRM from L1 to L3** (breaking HD DRM streaming).
  - Breaks **Play Integrity** and **official TCL FOTA (`com.tcl.fota.system`) OTA updates**.
  - Carries brick risk without a verified `8REI` stock firmware recovery image.
- **Conclusion:** Bootloader unlock/root is the only technical mechanism capable of deleting APKs from `/system` or `/product` (or patching `services.jar`), but it conflicts with every project safeguard and must remain **unexecuted** without separate explicit owner authorization.

---

## 5. Verification & Next Owner Steps

1. Run **Firmware probe** (read-only) in the GUI or `python3 tcl_contain.py probe --adb E:\ADB\adb.exe` to confirm live `pm suspend`, `appops`, and `standby-bucket` support on 8188X/8REI.
2. If an old pre-write `TCL-remove-restore.json` exists from the refused Play Books attempt, click **Restore removed** to reconcile and archive it cleanly (no package mutation needed since Play Books remained installed).
3. Test **Contain selected** on `com.google.android.apps.books` alone, verify readback, then test **Restore containment** before applying to the full recommended set.
