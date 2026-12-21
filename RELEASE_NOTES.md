Native PlayStation 5 port of **Monster Hunter Generations Ultimate** based on [MHGURecomp](https://github.com/morerokk/MHGURecomp).

### What's New in v0.1.6
- **PS5 App (`PPSA99888-v0.1.3.zip`):** Fixed multiplayer supply-box cursor auto-scroll bug with `08-better-inputs` by guarding `uUISupplyBox::input_update` (`main + 0x3AF5B4`) against the host-confirmation wait timer (`+0xB0`) and pickup cooldown (`+0xB4`) in `runtime/forge.c`.
- **PC Helper (`v0.1.5`):** Unchanged (native `hactool` `.nsp`/`.xci` extraction, `prod.keys` validation, bundled Python/LLVM auto-selection, SteamOS `.tar.gz`).

### Setup (Required Before Playing)
1. Download **MHGU-PS5-Helper** (Windows `.zip` or Linux/SteamOS `.tar.gz`) below.
2. On Linux/SteamOS, extract the `.tar.gz` archive and run `./MHGU-PS5-Helper`.
3. Open the Helper on your PC and point it at your own Switch v1.4.0 dump (`exefs` + `romfs` or `.nsp`/`.xci` + `prod.keys`).
4. Transfer to your PS5 over FTP or USB, then launch **MHGURecomp PS5**.

### Downloads
- **PPSA99888-v0.1.3.zip** — PS5 app (or install directly from ProsperoStore).
- **MHGU-PS5-Helper-v0.1.5-win-x64.zip** — Windows PC Helper.
- **MHGU-PS5-Helper-v0.1.5-linux-x64.tar.gz** — Linux / SteamOS PC Helper.

*No game files, firmware, or keys are included.*
