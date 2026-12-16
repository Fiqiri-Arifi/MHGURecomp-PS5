Native PlayStation 5 port of **Monster Hunter Generations Ultimate** based on [MHGURecomp](https://github.com/morerokk/MHGURecomp).

### What's New in v0.1.5
- **PS5 App (`PPSA99888-v0.1.2.zip`):** Native HDR10 (BT.2020 PQ) output (`SUPPORT_HDR` + RADV VideoOut PQ scanout), 4K / 120 Hz auto-detect, full-screen first-time setup page, native PS5 keyboard, online LDN relay, and mod support.
- **PC Helper (`v0.1.5`):**
  - Bundled native `hactool` for direct `.nsp`/`.xci` extraction on Windows and Linux/SteamOS (zero WSL2 required) with Base + v1.4.0 Update auto-pairing.
  - Automatic `prod.keys` sanitization and MHGU key validation.
  - Auto-selects bundled Python (`lz4`) + LLVM even if launched via system `python3`.
  - Shipped as `.tar.gz` for Linux/SteamOS so Dolphin/Ark preserves symlinks.

Thanks to **u/Sly-Choober** for SteamOS / Steam Deck testing and bug reports.

### Setup (Required Before Playing)
1. Download **MHGU-PS5-Helper** (Windows `.zip` or Linux/SteamOS `.tar.gz`) below.
2. On Linux/SteamOS, extract the `.tar.gz` archive and run `./MHGU-PS5-Helper`.
3. Open the Helper on your PC and point it at your own Switch v1.4.0 dump (`exefs` + `romfs` or `.nsp`/`.xci` + `prod.keys`).
4. Transfer to your PS5 over FTP or USB, then launch **MHGURecomp PS5**.

### Downloads
- **PPSA99888-v0.1.2.zip** — PS5 app (or install directly from ProsperoStore).
- **MHGU-PS5-Helper-v0.1.5-win-x64.zip** — Windows PC Helper.
- **MHGU-PS5-Helper-v0.1.5-linux-x64.tar.gz** — Linux / SteamOS PC Helper.

*No game files, firmware, or keys are included.*
