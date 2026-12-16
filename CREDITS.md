# Credits & Provenance

This port stands on the shoulders of a huge amount of open-source PlayStation 5 homebrew, Vulkan driver, and static recompilation work. Below is a full map of **every upstream project, what exact part of it was used, and where it lives in this repository**.

> **Disclaimer:** This project is provided **"AS IS"**, with **ABSOLUTELY NO WARRANTY** of any kind, express or implied. Use at your own risk.

---

## Core Upstream Runtime

### `morerokk/MHGURecomp` (`7f9fcd6b0014a529e50f81f17e6efb326a89cc2c`)
- **Author:** morerokk & contributors
- **License:** GPL-3.0-or-later
- **What we used:** The entire static-recompilation codegen (`tools/gen.py`), Switch HLE/SVC/NVN/Maxwell-to-Vulkan runtime (`runtime/`), FSR 3.1 / SGSR 2 integration, ImGui overlay, and `mods_catalog.json` mod ecosystem.
- **Where it is referenced:** `patches/MHGURecomp-ps5.patch` (all PS5 platform hooks, split-module loader call, dynamic BC3 `confirm_on_x` glyph swap, native PS5 keyboard hooks, and 2 standalone upstream bug-fix patches in `patches/upstream-*.patch`).

---

## PS5 Vulkan, RADV Driver & Platform Stack

### `mihawk-99/PS5_Vulkan` (`7f492b4c6f67a4e8c8c67a4272cfeef22abea9cc`)
- **Author:** mihawk-99
- **License:** MIT / GPL-3.0-or-later
- **What we used:**
  - `tools/radv-link.sh`, `tooling/native/app_crt.cpp`, `tooling/prospero-clang18`, `build/host/ps5-native-tool` (ELF→SELF signing & NID resolution), `runtime/libc.prx`, and `vendor/ps5/sdk/stubs/{agc_canary_link_stub.c,agc_driver_canary_link_stub.c}`.
  - `docs/HARDWARE_FINDINGS.md` & `jobs/r51-output-mode/` (documented the exact `param.json` `attribute3: 524352` / `0x80040` requirement for 120 Hz output and sandbox module loading behavior).
- **Where it is used:** `ps5/link-title.sh`, `ps5/sce_sys/param.json`, and the Stage 2 build pipeline.

### `mihawk-99/PS5_Mesa` (`75238ae4db3249803df3deeba47340f6de27962e`)
- **Author:** mihawk-99 & Mesa contributors
- **License:** MIT
- **What we used:** Static `libvulkan_radeon.ps5.a` (Mesa RADV Vulkan driver with PS5 `sceVideoOut` WSI in `src/vulkan/wsi/wsi_common_videoout.c`, including 119.88 Hz auto-negotiation and vblank cadence verification).
- **Where it is used:** Linked into `eboot.bin` via `ps5/link-title.sh`.

### `mihawk-99/PS5_PayloadSDK` (`88d6e41ec7ee7e76d871ff14cd78b5cc4c8e5989`)
- **Author:** John Törnblom & mihawk-99 (PS5_PayloadSDK fork)
- **License:** GPL-3.0-or-later
- **What we used:** `prospero-lld`, PS5 sysroot headers, and `sce_stubs` (`libkernel`, `libSceVideoOut`, `libSceAudioOut`, `libScePad`, `libSceUserService`, `libSceSystemService`, `libSceImeDialog`).
- **Where it is used:** Cross-compilation and linking in `ps5/link-title.sh` and `ps5/ime_ps5.c`.

### `mihawk-99/PS5_VulkanTemplate`
- **Author:** mihawk-99
- **License:** MIT
- **What we used:**
  - Title folder layout (`sce_sys/param.json`, `sce_module/libc.prx`, `attribute3: 0x80040` for 120 Hz, `kernel.flexibleMemorySize: 1 GiB`).
  - All 5 upstream PS5 homebrew agent skills (`ps5-homebrew`, `ps5-porting`, `ps5-console`, `ps5-release`, `ps5-agent-native`).
- **Where it is used:** `ps5/sce_sys/param.json` and `skills/`.

---

## PS5 Port Reference Implementations

### `mihawk-99/la-ps5`
- **Author:** mihawk-99
- **What we used:**
  - **Split-runtime W^X ELF64 `ET_DYN` module loader** (`ps5/module/loader.cpp` pattern: `0x4000`-aligned `PT_LOAD` mapping, strict `RW -> RX` `mprotect`, zero `PT_TLS`, runtime import table) so `eboot.bin` ships with zero lifted game code.
  - **Guest memory reservation (`GUEST_BASE = 0x1000000000`)**, virtual CWD filesystem shims, and `.hle*`/`.svc*` linker script preservation (`registries.ld`).
- **Where it is used:** `ps5/module_loader.{h,cpp}`, `ps5/tools/build-game-module.sh`, `ps5/platform_ps5.c`, `ps5/registries.ld`, and `patches/MHGURecomp-ps5.patch` (`runtime/gamelib.c`).

### `mihawk-99/PS5_Shipwright`
- **Author:** mihawk-99
- **What we used:**
  - POSIX/FreeBSD symbol shims (`ps5/src/shims.c`, `ps5dl_*` `--defsym` bindings and fast `clock_gettime` TSC wrapper).
  - **Sandbox system library loader pattern** (`sceKernelGetFsSandboxRandomWord()` + `/<word>/common/lib/<sprx>` + direct stub binding instead of `sceKernelDlsym`, from `ps5/src/platform.c`).
- **Where it is used:** `ps5/shims.c`, `ps5/link-title.sh`, and `ps5/ime_ps5.c`.

### `Cloudiny/bayo3-ps5-recomp` & `totk-ps5-recomp`
- **Authors:** Cloudiny & contributors
- **What we used:**
  - Weighted `VK_KHR_display` mode scorer (`vk_wsi_ps5.cpp` / `gfx_window_ps5.c` pattern) for selecting 1080p / 1440p / 4K and 60 Hz / 120 Hz modes cleanly instead of blind first-match fallback.
- **Where it is used:** `ps5/vulkan_surface_ps5.c`.

### `SDL_ps5` (`src/video/ps5/SDL_ps5keyboard.c`)
- **Authors:** SDL / PS5 homebrew contributors
- **What we used:** Reference `SceImeDialogParam` / `SceImeDialogResult` flow (`sceUserServiceGetForegroundUser` + `sceImeDialogInit` / `GetStatus` / `GetResult` / `Term`) verified against OpenOrbis and `shadps4-emu/shadPS4` `ime_common.h` UTF-16LE struct layout.
- **Where it is used:** `ps5/ime_ps5.c`.

---

## PC Helper & Distribution Ecosystem

- **`mstorsjo/llvm-mingw` (LLVM 23.1.7)** — Minimal `clang` + `ld.lld` extract bundled in `MHGU-PS5-Helper-v0.1.0-win-x64.zip` for 100% native Windows `mhgugame.so` compilation with zero WSL2 dependency.
- **`llvm/llvm-project` (LLVM 23.1.7 Linux x86-64)** — Minimal `clang` + `ld.lld` extract (`MAX_GLIBC=2.34`) bundled in `MHGU-PS5-Helper-v0.1.0-linux-x64.zip`.
- **`astral-sh/python-build-standalone` (CPython 3.13.18)** — Standalone relocatable Python + `tkinter` runtime bundled in the Linux helper.
- **`darkxex/ProsperoStore` & `darkxex/ps5-homebrew-catalog`** — PS5 homebrew catalog schema (`apps/PPSA99888.json`) and folder packaging spec.
- **Community Mod Authors** — All optional mods in `helper/mods_catalog.json` are fetched directly from their upstream sources at install time; zero third-party mod binaries are redistributed here.

## Home Screen Media (v0.1.1)
- **Icon (`ps5/sce_sys/icon0.png`):** `morerokk/MHGURecomp` `docs/images/logo.webp` (MIT), centered on a dark radial background.
- **BGM (`ps5/sce_sys/snd0.at9`):** Joth — *"Fantasy Orchestral Theme"* (CC0 1.0 Public Domain, OpenGameArt).

## Testing
- **u/Sly-Choober** — SteamOS / Steam Deck PC Helper testing and bug reports.
