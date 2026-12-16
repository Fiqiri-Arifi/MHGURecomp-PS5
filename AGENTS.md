# AGENTS.md — Agent Guide for Forking, Fixing, or Modifying MHGURecomp-PS5

> **Hygiene Rule:** Never commit, package, or upload copyrighted game dumps, `mhgugame.so`, `generated/*.c`, keys, firmware, copyrighted art/audio, `.env`, or console IP addresses.

This document is written for AI coding agents (Antigravity, Claude Code, Codex, Cursor, etc.) and engineers who want to inspect, modify, debug, or fork this PS5 port — including adapting this architecture to another Switch static recompilation (e.g. MH4U).

## 1. Read Skills First

Before changing PS5 platform code, linker scripts, or release packaging, read the bundled skills in `skills/`:
- `skills/ps5-recomp-preflight/SKILL.md` — Golden-kit checklist and common PS5 recomp traps.
- `skills/ps5-homebrew/SKILL.md` — PS5 RADV/Vulkan stack, `param.json`, memory budgets, `libc.prx`.
- `skills/ps5-porting/SKILL.md` — Cross-building, W^X, threading, upstream PR rules.
- `skills/ps5-console/SKILL.md` — Deploying over FTP, klog capture, graceful shutdown (`/data/mhgu/exit.flag`).
- `skills/ps5-release/SKILL.md` — Legal/hygiene gates, deterministic ZIP packaging, release notes.

## 2. Repository Map

| Path | Role |
| --- | --- |
| `ps5/module_loader.{h,cpp}` | W^X ELF64 `ET_DYN` loader (`0x4000`-aligned `PT_LOAD`, 76-symbol runtime resolver table) that loads `/data/mhgu/mhgugame.so` at startup so `eboot.bin` contains `0` lifted `T f_*` functions. |
| `ps5/tools/build-game-module.sh` | Reference script showing the exact `clang` + `ld.lld` flags (`--target=x86_64-unknown-none-elf -ffreestanding -march=znver2 -fPIC`, `-z max-page-size=0x4000`, no `PT_TLS`, no `.init_array`) that build `mhgugame.so`. |
| `ps5/platform_ps5.c` | Guest VA reservation (`GUEST_BASE = 0x1000000000`), klog stderr capture, `sceVideoOutGetResolutionStatus` auto-resolution detection, graceful exit flag watcher (`/data/mhgu/exit.flag`). |
| `ps5/vulkan_surface_ps5.c` | Weighted `VK_KHR_display` mode scorer (`want_120 = 1` auto-detect, raises `config_set_live_fps(120.0f)` on `>= 119 Hz` displays, falls back to 60 Hz cleanly). |
| `ps5/ime_ps5.{h,c}` | Native PS5 system keyboard (`libSceImeDialog.sprx`) loaded from `/<sceKernelGetFsSandboxRandomWord()>/common/lib/libSceImeDialog.sprx` with direct stub imports and UTF-8 ↔ UTF-16LE (`uint16_t`) conversion. Automatically falls back to ImGui OSK if unavailable. |
| `ps5/shims.c` | Missing POSIX shims (`ps5dl_*`), virtual-cwd `mhgu_opendir`/`mhgu_access`, and real RFC 1035 UDP DNS resolver (`mhgu_getaddrinfo`/`mhgu_freeaddrinfo`) overriding `libps5platform.a`'s `EAI_FAIL` stub. |
| `ps5/link-title.sh` | Links Stage 2 `eboot.elf` against RADV (`libvulkan_radeon.ps5.a`), `PS5_PayloadSDK` stubs, `app_crt.cpp`, and signs into `eboot.bin` via `ps5-native-tool`. |
| `ps5/registries.ld` | Preserves `.data.rel.ro.hle_impls` and `.data.rel.ro.services` under `--gc-sections`. |
| `ps5/sce_sys/param.json` | Title identity (`PPSA99888`), `attribute: 536870912` (`0x20000000`, `SUPPORT_HDR`), `attribute3: 524352` (`0x80040` for 120 Hz), `kernel.flexibleMemorySize: 1073741824` (1 GiB). |
| `patches/radv-videoout-hdr10.patch` | RADV `wsi_common_videoout.c` patch adding native HDR10 (`BT2100_PQ`) scanout, capability check (`size == 8`), and `(size, pixel_format)` buffer-set keying. |
| `patches/MHGURecomp-ps5.patch` | Complete clean diff against `morerokk/MHGURecomp @ 7f9fcd6b` (split gamelib loader, native IME hooks, dynamic BC3 `confirm_on_x` glyph swap in `prompts.c`, `menu_confirm.h` sync, PS5 audio/UI/Vulkan glue). |
| `patches/upstream-*.patch` | Two standalone upstream bug fixes (`runtime/hle/input.c` Npad offset `0x38 -> 0x30`; `runtime/hle/movie.c` `dec_dtor` & `dec_get_output_buffer_md`). |
| `helper/mhgu_core.py` | Platform-independent Python backend: NSZ/NSP/XCI + `prod.keys` extraction, `gen.py` invocation, native Windows/Linux LLVM `mhgugame.so` compilation, mod manager, 4-thread plain FTP / USB staging. |
| `helper/mhgu_ps5_helper.py` | Zero-dependency `tkinter`/`ttk` (`winnative` theme) 3-tab GUI (`Setup & Build`, `Mods & Save`, `Tools & Diagnostics`). |
| `helper/recomp/include/{math.h,string.h}` | Freestanding C headers (`__builtin_*` + pure-C IEEE-754 `ldexp`/`ldexpf`/`round`/`roundf`) enabling 100% native Windows & Linux cross-compilation of `mhgugame.so` with zero host libc/WSL2 dependency. |
| `helper/mods_catalog.json` | Upstream mod manifest (13 mods; `04-confirm-on-x` optional, `default: false`). |
| `prosperostore/PPSA99888.json` | Ready-to-submit `darkxex/ps5-homebrew-catalog` manifest template. |

## 3. Critical PS5 Invariants & Gotchas (Do Not Break These)

1. **Zero Lifted Game Code in `eboot.bin`:** Always verify `nm eboot.elf | grep -c ' T f_'` == `0`. All lifted game functions live exclusively in user-built `/data/mhgu/mhgugame.so`.
2. **120 Hz Requires `attribute3: 524352` (`0x80040`) in `param.json`:** Both PS5 `sceVideoOut` (`ConfigureOutput(15)` returns `0x80290016` without it) and `PS5_Mesa`'s `wsi_common_videoout.c` (`videoout_title_declares_high_frame_rate()`) require bit `0x40`. Safe on 60 Hz displays (`IsOutputSupported(15)` returns `0` → clean 59.94 Hz fallback).
3. **Sandbox System Library Loading (`libSceImeDialog.sprx`, etc.):**
   - Inside a PS5 title sandbox, `/system/common/lib/` does **not** exist (`0x80020002` `ENOENT`); use `/<sceKernelGetFsSandboxRandomWord()>/common/lib/<name>.sprx`.
   - `sceKernelDlsym` returns `0x80020003` (`ESRCH`) on system modules inside titles; link directly against the SDK `.so` stub and call `sceKernelLoadStartModule` before the first function call so PS5 binds imports lazily.
   - `SceImeDialogParam` strings are **16-bit UTF-16LE (`uint16_t*`)**, not 4-byte `wchar_t*`.
4. **DNS on PS5 (`libps5platform.a`):** `ps5_getaddrinfo` is a 4-instruction stub returning `EAI_FAIL (4)`. `ps5/link-title.sh` filters out `--defsym=getaddrinfo=ps5_getaddrinfo` and binds `mhgu_getaddrinfo` / `mhgu_freeaddrinfo` from `ps5/shims.c`.
5. **Graceful Exit:** Never force-kill (`ps5vkctl kill`) a running title; write `/data/mhgu/exit.flag` over FTP and wait for clean exit (`code 0`) before overwriting `eboot.bin`.
6. **Native HDR10 (BT.2020 PQ):** Implemented via `patches/radv-videoout-hdr10.patch` in `PS5_Vulkan/.deps/work/radv-src/src/vulkan/wsi/wsi_common_videoout.c` and `attribute: 536870912` (`0x20000000`, `SUPPORT_HDR`) in `ps5/sce_sys/param.json`. `sceVideoOutGetDeviceCapabilityInfo_` strictly requires `size == 8`, and VideoOut limits total buffer sets to 3 (keyed by `(size, pixel_format)` to avoid `0x80290001` flicker on HDR toggle).
7. **Linux / SteamOS Packaging:** Always distribute Linux PC Helpers as `.tar.gz` (never `.zip`) because KDE Ark / Dolphin on SteamOS extracts `.zip` symlinks (`python3`, `clang`, `ld.lld`) as plain text files.

## 4. How to Reconstruct & Build From Source

1. Clone exact upstream pins from `SOURCES.txt`:
   - `morerokk/MHGURecomp @ 7f9fcd6b` → apply `patches/MHGURecomp-ps5.patch`.
   - `mihawk-99/PS5_Vulkan @ 7f492b4c`, `mihawk-99/PS5_Mesa @ 75238ae4`, `mihawk-99/PS5_PayloadSDK @ 88d6e41e`.
2. Compile `MHGURecomp/runtime/` + `ps5/*.c` + `ps5/module_loader.cpp` with `PS5_Vulkan/tooling/prospero-clang18` (`-D__PROSPERO__ -march=znver2`), then link via `ps5/link-title.sh`.
3. Verify:
   - `ps5-native-tool self --inspect eboot.bin` → `integrity: valid`
   - `nm eboot.elf | grep -c ' T f_'` → `0`
   - `readelf -d eboot.elf | grep NEEDED` → only standard PS5 system `.prx` libs (including `libSceImeDialog.prx`)
4. Package `PPSA99888-vX.Y.Z.zip` with `PPSA99888/` at archive root (`eboot.bin`, `sce_module/libc.prx`, `sce_sys/param.json`, clean 512×512 `sce_sys/icon0.png`, `THIRD_PARTY_NOTICES.md`) and run a full hygiene scan before publishing.

## 5. Adapting This Stack to Another Switch Recomp

To port another Switch static recompilation using this exact architecture:
1. Keep `ps5/module_loader.{h,cpp}`, `ps5/vulkan_surface_ps5.c`, `ps5/ime_ps5.{h,c}`, `ps5/shims.c`, `ps5/link-title.sh`, and `helper/recomp/include/{math.h,string.h}` almost verbatim.
2. Export the new game's lifted function tables from `game.so` (matching `ps5/tools/build-game-module.sh` — `0x4000` page alignment, zero `PT_TLS`, zero `.init_array`).
3. Update `helper/mhgu_core.py` with the new title's NSO base addresses and codegen CLI arguments.
