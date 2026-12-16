# Third-Party Notices

This PlayStation 5 homebrew port and companion PC helper bundle or link the
following open-source components. No copyrighted game code, game assets, keys,
or console firmware are included in any package or repository.

| Component | Upstream / Fork | License |
| --- | --- | --- |
| MHGURecomp runtime & tools | `morerokk/MHGURecomp` (`7f9fcd6b`) | GPL-3.0-or-later |
| PS5_Vulkan (RADV winsys, platform, native-tool, libc.prx) | `mihawk-99/PS5_Vulkan` (`7f492b4c`) | MIT / GPL-3.0-or-later |
| PS5_Mesa (Mesa RADV for PS5 VideoOut) | `mihawk-99/PS5_Mesa` (`75238ae4`) | MIT |
| PS5_PayloadSDK | `mihawk-99/PS5_PayloadSDK` (`88d6e41e`) | GPL-3.0-or-later |
| SDL3 | `libsdl-org/SDL` | zlib |
| Dear ImGui / cimgui | `ocornut/imgui` | MIT |
| FFmpeg (libavformat / libavcodec / libavutil) | `FFmpeg/FFmpeg` | LGPL-2.1-or-later |
| shaderc | `google/shaderc` | Apache-2.0 |
| zstd | `facebook/zstd` | BSD-3-Clause |
| AMD FidelityFX FSR 3.1 | `GPUOpen-LibrariesAndSDKs/FidelityFX-SDK` | MIT |
| Qualcomm Snapdragon GSR 2 | `SnapdragonStudios/snapdragon-gsr` | BSD-3-Clause |
| LLVM / Clang / LLD 23.1.7 (bundled in PC Helpers) | `llvm/llvm-project` | Apache-2.0 WITH LLVM-exception |
| CPython 3.13 (bundled in PC Helpers) | `python/cpython` / `astral-sh/python-build-standalone` | PSF-2.0 |
| python-lz4 | `python-lz4/python-lz4` | BSD-3-Clause |
| hactool (Switch NSP/XCI extraction, bundled in PC Helpers) | `SciresM/hactool` | ISC |

Full source code and build patches for all modified components are published
alongside this release and listed in `SOURCES.txt`.

## Home Screen Icon & Background Music
- **MHGURecomp logo** (`ps5/sce_sys/icon0.png`): adapted from `morerokk/MHGURecomp` (`docs/images/logo.webp`), MIT License.
- **"Fantasy Orchestral Theme"** by **Joth** (`ps5/sce_sys/snd0.at9`): CC0 1.0 Universal (Public Domain), https://opengameart.org/content/fantasy-orchestral-theme
