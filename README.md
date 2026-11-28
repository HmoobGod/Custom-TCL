# Custom-TCL — R2 development candidate

Reversible ADB tools for TCL Tab 8 Gen 2 (8188X), Android 14, firmware 8REI. Python 3 standard library only. No root, permanent package removal, firmware changes or thermal/security overrides.

## Read-only use
From Windows platform-tools with the scripts present:

- `py -3 tcl_system.py preview` — approved package and manufacturer observation states.
- `py -3 tcl_system.py sample --seconds 10` — interval CPU busy percent if readable, RAM/swap, uptime, battery temperature, CPU policy frequencies/governors and available devfreq nodes. A null field is unavailable, not zero. devfreq nodes are not assumed to be GPU; reported frequency units are driver-dependent. CPU policy frequency is not proof of actual core clocks or sustained performance.
- `py -3 tcl_ui.py preview` — current animation settings.

For repeatable tests use the same workload, elapsed uptime, charging state, temperature and settings; sample several times before and after changes. Keep reports and journals private. Do not commit device serials or raw reports.

## Opt-in candidates (mock tests only)

`py -3 tcl_system.py apply --packages com.google.android.apps.books --confirm` disables only explicitly named packages from the four-app allowlist. `py -3 tcl_system.py restore --confirm` restores that tool's recorded original states. It cannot restore legacy PowerShell journals. Keep the original v0.1 journal and script separately; never rerun legacy Apply because it lists protected apps. This tool does not authorize new manufacturer debloat.

`py -3 tcl_ui.py apply --confirm` sets only animation scales above 0.5; `py -3 tcl_ui.py restore --confirm` restores them. Shorter animations are not evidence of improved CPU/GPU performance. Neither tool has real Windows/ADB or tablet validation. Review and batch-test before using mutation modes. Retain journals and locks; if interrupted, inspect the recovery state before clearing a stale lock. Different journal paths do not share a global lock, so do not run overlapping mutation sessions. No measured performance gain from R2 yet.

## Research basis
- Android ART Service (Android 14+): https://source.android.com/docs/core/runtime/configure/art-service — investigate profile-guided compilation after inspecting current filters, not blind forced compilation.
- Linux CPU frequency: https://docs.kernel.org/admin-guide/pm/cpufreq.html
- Linux devfreq: https://docs.kernel.org/driver-api/devfreq.html
- UAD-NG classifications: https://github.com/Universal-Debloater-Alliance/universal-android-debloater-next-generation/wiki/Debloat-Lists — generic classifications are not exact firmware evidence. No third-party code copied.

Run `python -m unittest -v` for synthetic tests.
