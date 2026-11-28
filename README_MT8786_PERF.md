# Custom-TCL — MediaTek MT8786V/N CPU/GPU Performance & Firmware Compatibility

**Target device:** TCL Tab 8 Gen 2 (`8188X`, `Venus_WF_NA_OM`), MediaTek `MT8786V/N` (Helio G80 family: 2× Cortex-A75 @ up to 2.0 GHz + 6× Cortex-A55 @ up to 1.8 GHz, ARM Mali-G52 MC2 @ up to 950 MHz), Android 14, firmware `8REI`.

**Base checkpoint:** PR10 `e467360546881d10522e71bac68856eac1f0c4e6` (`chatgpt/optional-background`)
**Branch:** `antigravity/mt8786-perf`

---

## 1. Confirmed MT8786V/N Stack on Exact `8188X` / `8REI` Firmware

Observed directly in the owner's `TCL_Report.txt` runtime capture:
- **CPU / Power HAL:** `vendor.mediatek.hardware.mtkpower@1.0-service`
- **GPU & Frame Pacing:** ARM Mali-G52 MC2 (`kworker/u17:0-mali_jd`, `gpuservice`, `surfaceflinger`), MediaTek `fpsgo` (Frame-rate-based Performance & Scheduling Governor), `getgameserver`
- **Thermal Protection (strictly preserved):** `android.hardware.thermal@2.0-service.mtk`, `thermald`, `thermal`, `thermalloadalgod`

---

## 2. Distinct Non-Root CPU/GPU Improvements Implemented ([`tcl_mtk_perf.py`](tcl_mtk_perf.py))

1. **Read-Only MT8786 CPU/GPU & Firmware Compatibility Audit (`probe_mt8786`):**
   - Zero device writes. Audits `policy0`/`policy6` CPU clusters (`related_cpus`, `scaling_governor`, min/cur/max kHz), Mali-G52 GLES/Vulkan/ANGLE driver & devfreq/GED nodes, `dumpsys display` refresh rates (computing integer-divisor FPS caps), `dumpsys thermalservice` status, `dumpsys power` `mFixedPerformanceModeEnabled`, HAL presence, and per-package Android 14 `cmd game list-modes` support.
2. **Reversible Android 14 GPU Backbuffer Downscale & FPS Pacing (`apply_gpu_intervention` / `restore_gpu_intervention`):**
   - Uses official Android 14 `cmd game set --mode performance --downscale 0.9|0.8|0.7 [--fps <cap>] --user 0 <pkg>` + `cmd game mode --user 0 performance <pkg>`.
   - Per [Android Game Mode Interventions](https://developer.android.com/games/optimize/adpf/gamemode/gamemode-interventions), conservative WindowManager backbuffer resizing (≥ 0.7) can reduce Mali-G52 GPU load by up to ~30% and system power by ~10% on GPU-bound games without touching clocks or thermal limits.
   - Enforces allowlisted packages (`GAMES`), integer-divisor FPS cap validation against panel refresh rates, pre-write fsynced journal (`TCL-gpu-intervention-restore.json`, schema `gpu-int-1`), readback verification via `cmd game list-modes` + `dumpsys game`, clean restoration via `cmd game reset --user 0 <pkg>` + original mode restore, and mutual exclusion with `TCL-game-restore.json`.
3. **Thermal-Gated PowerHAL Fixed-Performance Mode (`apply_fixed_perf` / `restore_fixed_perf`):**
   - Uses official Android 14 `cmd power set-fixed-performance-mode-enabled true|false` (backed by `mtkpower@1.0-service` `Mode.FIXED_PERFORMANCE`).
   - Strictly refuses to activate if `dumpsys thermalservice` reports `MODERATE` or higher thermal throttling (or if thermal status is unreadable).
   - Preserves all thermal daemons (`thermald`, `thermalloadalgod`), verifies `dumpsys power` `mFixedPerformanceModeEnabled` readback, journals to `TCL-fixed-perf-restore.json` (`fixed-perf-1`), and automatically resets on reboot or restore.

---

## 3. Safeguards & Verification

- **Preserves:** All **198 PR10 baseline tests** untouched, Photos disabled (`TCL-oem-restore.json` untouched), all protected apps, Widevine DRM, thermal daemons, OTA updates, and existing recovery journals.
- **No root, no bootloader unlock, no sysfs clock/voltage writes, no thermal bypass.**
- **Automated tests:** **205 tests PASS** under Linux Xvfb (`198` preserved + `7` new tests in [`test_tcl_mtk_perf.py`](test_tcl_mtk_perf.py)); `py_compile` PASS across all `.py` files.
- **Physical tablet status:** Live `MT8786 probe` and hardware-measured FPS/thermal validation remain pending owner execution on `8188X`/`8REI`.
