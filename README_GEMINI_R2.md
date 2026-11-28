# R2 parallel diagnostics — Gemini contribution, ChatGPT review and corrections

Read-only diagnostics candidate for TCL 8188X, Android 14, exact R2 8REI fingerprint. Run `python tcl_gemini_diag.py --adb PATH_TO_ADB --output private/diag.json` (create private directory first). Use `--all-art` for all detected dexopt entries; otherwise eight protected package IDs are inspected. Reports can contain private installed app names, paths, and firmware details; never publish them. One authorized device is selected or explicitly pinned with `--serial`. No hardware test has been performed.

- ART: parse `dumpsys package dexopt`; no recognized records means unavailable, not success. Suggested non-forced speed-profile commands are text ONLY, not executed; a filter is not a performance measurement or proof that compilation will help. Do not compile every candidate indiscriminately. A profile may be unavailable and low disk space can affect filters.
- Manufacturer: inspect nine allowlisted package dumps for primary-user state, version, code path, shared user, requested permissions and visible service-name matches. Missing/denied probes are unknown. This is partial evidence, not complete manifest, receiver, provider or dependency analysis. No manufacturer mutation is authorized by this collector.
- CPU/devfreq: inspect dynamically discovered policy/node names and optional MediaTek paths; values and units are driver dependent, GPU name is only a hint. Display metadata is not FPS. Do not clear SurfaceFlinger counters. Permission denial is not an absence proof.

## Community references (no third-party code copied)
- UAD-NG GPL-3.0: https://github.com/Universal-Debloater-Alliance/universal-android-debloater-next-generation ; issue https://github.com/Universal-Debloater-Alliance/universal-android-debloater-next-generation/issues/779 lists `com.tct.smart.nps`, not a verified function or safe disablement decision.
- https://github.com/KushagraKarira/Debloat/blob/master/Android/TCL mentions `com.tct.onetouchbooster`; no exact tablet firmware proof.
- https://github.com/Gathin23/cleanyourtv/blob/main/examples/tcl-32s5400a/debloat.txt identifies updater on a different TV build; https://github.com/Gathin23/cleanyourtv/blob/main/examples/tcl-65c6k-google-tv/debloat.txt describes additional roles on another TV. Treat `ttvs` as protected pending exact tablet evidence, not a universal updater claim.
- https://source.android.com/docs/core/runtime/configure/art-service — ART Service Android 14+; do not claim universal startup percentage improvements.
- https://android.googlesource.com/platform/frameworks/native/+/d647d6cde7f28d83dd03aeff48c3f1bdfe4622df/services/surfaceflinger/SurfaceFlinger.cpp — latency-clear is a clearStats action; removed.

## Test evidence
`python -m unittest -v` : 47 tests pass (27 unchanged R2 tests, nine original Gemini cases updated for stricter semantics, eleven new regression tests). `python -m py_compile *.py` passes. Synthetic only; physical output grammar, ADB permissions, full manifests, and performance benefit remain unverified. Original Gemini archive retained privately unchanged. Candidate isolated; no merge or device write.
