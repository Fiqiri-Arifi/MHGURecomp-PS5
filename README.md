<p align="center">
  <img src="ps5/sce_sys/icon0.png" alt="MHGURecomp PS5" width="160">
</p>

# MHGURecomp PS5 — Monster Hunter Generations Ultimate for PlayStation 5 (`PPSA99888`)

Native PlayStation 5 homebrew port of **Monster Hunter Generations Ultimate** (Nintendo Switch v1.4.0), built on [morerokk/MHGURecomp](https://github.com/morerokk/MHGURecomp) and rendering natively through Mesa RADV Vulkan (`VK_KHR_display` / `sceVideoOut`) on `PS5_Vulkan` + `PS5_PayloadSDK`. Available on **ProsperoStore** and [GitHub Releases](https://github.com/Fiqiri-Arifi/MHGURecomp-PS5/releases/latest).

> **Bring your own game dump:** No games, BIOS, console firmware, or decryption keys are included. Only use legally obtained backups of games you own and keys dumped from hardware you own.

## Features

- **Up to 4K & 120 Hz Auto-Detect:** Declares `attribute3: 524352` (`0x80040`) in `param.json`. Locks **119.9 FPS** on 120 Hz displays (4K render / 1440p120 output, `7.5 GiB` DMEM free) and falls back cleanly to **60.0 FPS** on 60 Hz displays.
- **Native HDR10 (BT.2020 PQ):** Declares `attribute: 536870912` (`0x20000000`, `SUPPORT_HDR`) in `param.json` with RADV `wsi_common_videoout.c` PQ scanout (`patches/radv-videoout-hdr10.patch`), selectable in-game when connected to an HDR10 display.
- **Full-Screen First-Time Setup Page:** Launching `PPSA99888` before transferring game files displays an on-screen status checklist (`/data/mhgu/mhgugame.so`, `exefs/main`, `romfs/nativeNX`) and setup instructions (Triangle to re-check, Cross/Circle to exit).
- **Native PlayStation 5 System Keyboard:** Uses `libSceImeDialog.sprx` with DualSense L3+R3 gyro typing for chat and naming prompts, with an automatic ImGui DualSense OSK fallback.
- **Online Multiplayer (LDN Relay):** Includes a UDP RFC 1035 DNS resolver (`ps5/shims.c`) for Local Play hubs.
- **Mods & DualSense Controls:** Supports RomFS texture packs and Forge `.nro` plugins, optional World/Wilds weapon controls, and dynamic lossless BC3 A/B face-button glyph swap when `confirm_on_x` is enabled.
- **All-in-One Windows & Linux PC Helpers:** Self-contained Win32 `.exe` (`.zip`) and standalone Linux/SteamOS bundle (`.tar.gz`) with portable LLVM 23.1.7 and `hactool` — extracts `.nsp`/`.xci` dumps natively (zero WSL2 required, automatic `prod.keys` sanitization/validation, Base + v1.4.0 Update auto-pairing), compiles `/data/mhgu/mhgugame.so` locally, manages optional mods, transfers over FTP (`ftpsrv` / `etaHEN`) or USB, and includes 1-click **Export Save / Import Save** (with all Forge mod plugin `.ini`s and backups).

### Split Zero-Game-Code Architecture

`eboot.bin` contains **zero** lifted game functions (`0` `T f_*` symbols). At startup it dynamically loads `/data/mhgu/mhgugame.so` (built locally on your PC from your own Switch v1.4.0 dump) through a W^X ELF64 `ET_DYN` loader (`ps5/module_loader.cpp`).

## Quick Start

1. Download the latest **MHGU-PS5-Helper** (Windows `.zip` or Linux/SteamOS `.tar.gz`) from [GitHub Releases](https://github.com/Fiqiri-Arifi/MHGURecomp-PS5/releases/latest) (you can also install `PPSA99888` directly from **ProsperoStore** on your PS5). On Linux/SteamOS, extract the `.tar.gz` and run `./MHGU-PS5-Helper`.
2. Launch `MHGU-PS5-Helper` and point it at your legally dumped Switch v1.4.0 game files (`exefs` + `romfs`, or `.nsp`/`.xci` + `prod.keys`).
3. Click **Build & Deploy All** to transfer over FTP (LAN/Wi-Fi) or **Stage to USB** for offline transfer.
4. Launch **MHGURecomp PS5** (`PPSA99888`) on your PS5.

## Tested Status (PS5 Slim, FW 13.60)

- Split runtime load: `/data/mhgu/mhgugame.so` (`100 MiB` span, `6,417` pages, `72,695 + 28,089` functions)
- 4K render / 1440p120 output: **119.9 FPS** steady, `7,478 MiB` largest DMEM free, `856 MiB` flexible memory free, `libc_fb=0`
- 4K60 output: **60.0 FPS** steady, `5,580` shaders translated + `731` cached (`0` failed)
- Native HDR10 (BT.2020 PQ) output: verified live on PS5
- Native PS5 `libSceImeDialog.sprx` keyboard: verified live in chat and naming prompts
- Clean exit via `/data/mhgu/exit.flag`: `code 0`

## Documentation, Credits & Agent Guide

- **Project Website:** https://fiqiri-arifi.github.io/MHGURecomp-PS5/
- **ProsperoStore Catalog Entry:** [darkxex/ps5-homebrew-catalog (`apps/PPSA99888.json`)](https://github.com/darkxex/ps5-homebrew-catalog/blob/main/apps/PPSA99888.json)
- **Human-readable credits & file-by-file provenance:** [CREDITS.md](CREDITS.md)
- **Agent / developer guide (for forking, fixing, or modifying):** [AGENTS.md](AGENTS.md)
- **Bundled agent skills used to build this port:** [skills/](skills/)
- **Licenses & exact upstream pins:** [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) and [SOURCES.txt](SOURCES.txt)

*PlayStation and DualSense are registered trademarks of Sony Interactive Entertainment Inc. This project is an independent, unofficial homebrew effort and is not affiliated with or endorsed by Sony or Capcom.*
