# Custom-TCL — MediaTek MT8786V/N GPU Backbuffer Scale & Firmware Compatibility (Corrected)

**Target device:** TCL Tab 8 Gen 2 (`8188X`, `Venus_WF_NA_OM`), MediaTek `MT8786V/N` (Helio G80 family: 2× Cortex-A75 @ up to 2.0 GHz + 6× Cortex-A55 @ up to 1.8 GHz, ARM Mali-G52 MC2 @ up to 950 MHz), Android 14, firmware `8REI`.

**Base checkpoint:** PR10 `e467360546881d10522e71bac68856eac1f0c4e6` (`chatgpt/optional-background`)
**Branch:** `antigravity/mt8786-perf`
**Independent review addressed:** `12lCIDTCZRV2B6ngYD9QDTlkslFoviRSO`

---

## 1. All Five Independent-Review Defects Corrected

1. **Prior override preservation & mode-scoped reset (`tcl_mtk_perf.py`):**
   - `preview_gpu_intervention` / `apply_gpu_intervention` refuse when any preexisting `performance`-mode override (`downscale` or `fps`) is already present (never erases prior overrides whose provenance is unknown).
   - `restore_gpu_intervention` executes **mode-scoped** `cmd game reset --mode performance --user 0 <pkg>` (never unscoped `cmd game reset`), preserving overrides on other modes (e.g., `battery`).
2. **External-edit refusal & exact per-user package pin (`pin_game_package`, schema `gpu-int-2`):**
   - Pins exact `uid`, `version`, `path`, `installed=true`, and `enabled in (0, 1)` in journal schema `gpu-int-2`.
   - `restore_gpu_intervention` validates device identity, package pin, current mode, and current `performance`-mode override before any write — refusing to overwrite external downscale/FPS edits or mismatched package versions, and verifying both mode and override absence after rollback.
3. **Positive readback & exact package/mode parsing (`parse_game_config`):**
   - `apply_gpu_intervention` requires positive non-`None` `performance_downscale` matching the exact requested factor (and no unexpected FPS cap) — missing/unreadable `dumpsys game` output fails closed instead of reporting `changed=True`.
   - `parse_game_config` uses exact package-token boundaries (so `com.retroarch` never matches `com.retroarch.aarch64`) and isolates `mode=performance`/`mode=2` from other modes, failing closed on ambiguous un-scoped lines.
4. **No automatic FPS cap & fail-closed refresh-rate validation (`valid_fps_caps`):**
   - Focused on genuine GPU backbuffer resolution downscaling (`0.9` / `0.8` / `0.7`) with no automatic FPS cap.
   - `valid_fps_caps([])` returns `[]` (unknown display never permits FPS caps).
5. **Single-pass thermal parser & removal of indefinite Fixed-Performance mutation:**
   - `parse_thermal_status` matches numeric and named `Current Status:` lines in a single regex and fails closed on contradictory/duplicate lines (`Current Status: 0` + `Current Status: SEVERE`).
   - Removed indefinite global Fixed-Performance mutation controls from `tcl_mtk_perf.py` and `tcl_gui.py` (Android's `FIXED_PERFORMANCE` is for repeatable benchmarking, not daily max-speed use). Read-only `probe_mt8786` reports missing readings as `None` (unknown) and service-list matches as hints only.

---

## 2. Safeguards & Verification

- **Preserves:** All **198 PR10 baseline tests** untouched, Photos disabled (`TCL-oem-restore.json` untouched), all protected apps, Widevine DRM, thermal daemons, OTA updates, and existing recovery journals.
- **Automated tests:** **208 tests PASS** under Linux Xvfb (`198` PR10 baseline + `10` hardened MT8786 tests in [`test_tcl_mtk_perf.py`](test_tcl_mtk_perf.py)); `py_compile` PASS across all `.py` files.
- **Physical tablet status:** Live `MT8786 probe` and hardware-measured GPU/thermal validation remain pending owner execution on `8188X`/`8REI`; actual GPU benefit depends on app and OEM support.
