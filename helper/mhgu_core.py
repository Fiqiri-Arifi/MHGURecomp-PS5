#!/usr/bin/env python3
"""MHGU-PS5-Helper core engine (stdlib-only, offline-safe, bloat-less FTP).

Builds the external ELF64 ET_DYN game module (mhgugame.so) from a user's own
MHGU v1.4.0 exefs/romfs dump, generates tuned PS5 mhgurecomp.ini presets,
downloads optional upstream mods, and deploys over plain FTP (no extra PS5
payloads required) or exports to a verified USB staging folder.
"""
from __future__ import annotations

import concurrent.futures
import dataclasses
import ftplib
import hashlib
import json
import os
import queue
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

HELPER_VERSION = "0.1.5"
TITLE_ID = "PPSA99888"
EXPECTED_BUILD_ID = "FB08F1D20FD1204FE7070672777F869B"
EXPECTED_MAIN_SHA256 = "b3935415499549adaf4c0e89822831daa175cfd456a7990791c79be3997645ef"
GAMELIB_ID = "ps5-dev"
MAX_MODULE_BYTES = 256 * 1024 * 1024

BASE_DIR = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent
)
RECOMP_DIR = BASE_DIR / "recomp"
APP_DIR = BASE_DIR / "app" / TITLE_ID
CATALOG_PATH = BASE_DIR / "mods_catalog.json"

_NO_WIN = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0

LogFn = Callable[[str], None]
ProgressFn = Callable[[float, str], None]


@dataclasses.dataclass
class DumpInfo:
    ok: bool
    source_path: str
    kind: str  # "folder", "zip", "nsz_nsp", "missing", "invalid"
    exefs_path: Optional[str] = None
    romfs_path: Optional[str] = None
    base_pkg: Optional[str] = None
    upd_pkg: Optional[str] = None
    build_id: str = ""
    romfs_count: int = 0
    missing_items: List[str] = dataclasses.field(default_factory=list)
    instructions: str = ""


@dataclasses.dataclass
class ToolchainInfo:
    ok: bool
    mode: str  # "bundled", "system", "wsl", "missing"
    clang: str = ""
    lld: str = ""
    strip: str = ""
    python: str = ""
    detail: str = ""
    instructions: str = ""


def _read_nso_build_id(data: bytes) -> str:
    if len(data) < 0x60 or data[:4] != b"NSO0":
        return ""
    return data[0x40:0x50].hex().upper()


def _find_exefs_romfs_in_dir(root: Path) -> Tuple[Optional[Path], Optional[Path]]:
    # Check direct children first, then up to 2 levels deep.
    for depth in range(3):
        if depth == 0:
            candidates = [root]
        elif depth == 1:
            candidates = [p for p in root.iterdir() if p.is_dir()] if root.is_dir() else []
        else:
            candidates = []
            if root.is_dir():
                for p in root.iterdir():
                    if p.is_dir():
                        try:
                            candidates.extend(q for q in p.iterdir() if q.is_dir())
                        except OSError:
                            pass
        for cand in candidates:
            ex = cand / "exefs"
            ro = cand / "romfs"
            if (ex / "main").is_file():
                return ex, (ro if ro.is_dir() else None)
            # Also handle flat game folder (main + sdk directly in cand)
            if (cand / "main").is_file() and (cand / "sdk").is_file():
                parent_ro = cand.parent / "romfs"
                return cand, (parent_ro if parent_ro.is_dir() else None)
    return None, None


SWITCH_PKG_EXTS = (".nsp", ".xci", ".nsz")


def _pair_switch_packages(
    pkgs: List[Path],
    selected: Optional[Path] = None,
) -> Tuple[Optional[str], Optional[str], bool]:
    """Return (base_pkg, upd_pkg, is_single_merged) from a list of .nsp/.xci/.nsz files."""
    if not pkgs:
        return None, None, False
    # Filter out tiny DLC packages (< 10 MiB or DLC title ID 0100770008DD9xxx)
    non_dlc = [
        f for f in pkgs
        if "0100770008DD9" not in f.name.upper() and f.stat().st_size >= 10 * 1024 * 1024
    ]
    candidates = sorted(non_dlc or pkgs, key=lambda f: f.stat().st_size, reverse=True)

    if len(candidates) == 1:
        f = candidates[0]
        un = f.name.upper()
        is_upd_only = ("0100770008DD8800" in un or "V262144" in un or "UPDATE" in un) and f.stat().st_size < 4 * 1024 * 1024 * 1024
        if is_upd_only:
            return None, str(f), False
        return str(f), None, True

    base_pkg: Optional[str] = None
    upd_pkg: Optional[str] = None
    for f in candidates:
        un = f.name.upper()
        if "0100770008DD8800" in un or "V262144" in un or "1.4.0" in un or "UPDATE" in un or "UPD" in un:
            upd_pkg = upd_pkg or str(f)
        elif "0100770008DD8000" in un or "[V0]" in un or "BASE" in un:
            base_pkg = base_pkg or str(f)

    # Size-based fallback when filenames are generic (e.g. game.nsp + update.nsp)
    if not base_pkg and not upd_pkg:
        if len(candidates) == 1:
            return str(candidates[0]), None, True
        base_pkg = str(candidates[0])
        upd_candidates = [f for f in candidates[1:] if str(f) != base_pkg and f.stat().st_size < 2 * 1024 * 1024 * 1024]
        upd_pkg = str(upd_candidates[0]) if upd_candidates else str(candidates[-1])
    elif base_pkg and not upd_pkg and len(candidates) >= 2:
        for f in candidates:
            if str(f) != base_pkg:
                upd_pkg = str(f)
                break
    elif upd_pkg and not base_pkg and len(candidates) >= 2:
        for f in candidates:
            if str(f) != upd_pkg:
                base_pkg = str(f)
                break
    elif base_pkg and not upd_pkg and len(candidates) == 1:
        return base_pkg, None, True
    elif upd_pkg and not base_pkg and len(candidates) == 1:
        # User only has update file? Let extract_nsz_nsp or caller see upd_pkg without base
        return None, upd_pkg, False

    return base_pkg, upd_pkg, False


def _scan_switch_packages(root: Path) -> List[Path]:
    """Scan root and 1 subfolder level deep for .nsp/.xci/.nsz files."""
    pkgs: List[Path] = []
    if not root.is_dir():
        return pkgs
    for entry in root.iterdir():
        if entry.is_file() and entry.suffix.lower() in SWITCH_PKG_EXTS:
            pkgs.append(entry)
        elif entry.is_dir():
            try:
                for sub in entry.iterdir():
                    if sub.is_file() and sub.suffix.lower() in SWITCH_PKG_EXTS:
                        pkgs.append(sub)
            except OSError:
                pass
    return sorted(pkgs, key=lambda f: f.stat().st_size, reverse=True)


def find_prod_keys(user_keys_path: str = "", dump_path: str = "") -> Optional[str]:
    """Locate prod.keys (or ProdKeys*.zip) from user input or common emulator paths."""
    raw = user_keys_path.strip().strip('"').strip("'")
    if raw:
        kp = Path(raw)
        if kp.is_file():
            return str(kp)
        if kp.is_dir() and (kp / "prod.keys").is_file():
            return str(kp / "prod.keys")

    candidates: List[Path] = []
    if dump_path:
        dp = Path(dump_path.strip().strip('"').strip("'"))
        d_dir = dp if dp.is_dir() else dp.parent
        candidates.extend([
            d_dir / "prod.keys",
            d_dir / "keys" / "prod.keys",
            d_dir.parent / "prod.keys",
        ])
    home = Path.home()
    candidates.append(home / ".switch" / "prod.keys")
    if os.name == "nt":
        appdata = Path(os.environ.get("APPDATA", str(home / "AppData" / "Roaming")))
        candidates.extend([
            appdata / "Ryujinx" / "system" / "prod.keys",
            appdata / "yuzu" / "keys" / "prod.keys",
            appdata / "eden" / "keys" / "prod.keys",
            appdata / "suyu" / "keys" / "prod.keys",
        ])
    else:
        xdg = Path(os.environ.get("XDG_DATA_HOME", str(home / ".local" / "share")))
        candidates.extend([
            home / ".config" / "Ryujinx" / "system" / "prod.keys",
            xdg / "yuzu" / "keys" / "prod.keys",
            xdg / "eden" / "keys" / "prod.keys",
        ])
    candidates.append(BASE_DIR / "prod.keys")
    for c in candidates:
        try:
            if c.is_file():
                return str(c)
        except OSError:
            pass
    return None


_KEYS_64_HEX = {
    "header_key",
    "header_key_source",
    "sd_card_nca_key_source",
    "sd_card_save_key_source",
}
_KEYS_32_HEX = {
    "aes_kek_generation_source",
    "aes_key_generation_source",
    "key_area_key_application_source",
    "key_area_key_ocean_source",
    "key_area_key_system_source",
    "titlekek_source",
    "header_kek_source",
    "xci_header_key",
    "master_key_source",
    "per_console_key_source",
    "save_mac_kek_source",
    "save_mac_key_source",
    "keyblob_mac_key_source",
}
_INDEXED_32_PREFIXES = (
    "master_key_",
    "titlekek_",
    "key_area_key_application_",
    "key_area_key_ocean_",
    "key_area_key_system_",
)


def _is_hex_str(s: str) -> bool:
    return bool(s) and all(c in "0123456789abcdefABCDEF" for c in s)


def sanitize_and_validate_prod_keys(raw_text: str) -> Tuple[str, List[str], List[str]]:
    """Filter prod.keys to valid hactool keys, skipping malformed/wrong-length entries."""
    kept: dict[str, str] = {}
    warnings: List[str] = []
    for lineno, raw_line in enumerate(raw_text.lstrip("\ufeff").splitlines(), 1):
        line = raw_line.split("#", 1)[0].split(";", 1)[0].strip()
        if not line or "=" not in line:
            continue
        k, v = line.split("=", 1)
        key = k.strip().lower()
        val = v.strip().replace(" ", "").lower()

        expected_len: Optional[int] = None
        if key in _KEYS_64_HEX:
            expected_len = 64
        elif key in _KEYS_32_HEX:
            expected_len = 32
        else:
            for pref in _INDEXED_32_PREFIXES:
                if key.startswith(pref):
                    suffix = key[len(pref):]
                    if len(suffix) == 2 and _is_hex_str(suffix):
                        expected_len = 32
                    break

        if expected_len is None:
            continue
        if len(val) != expected_len or not _is_hex_str(val):
            warnings.append(f"line {lineno}: {key} skipped (expected {expected_len} hex digits, got {len(val)})")
            continue
        kept[key] = val

    missing: List[str] = []
    has_header = "header_key" in kept or (
        "header_kek_source" in kept
        and "header_key_source" in kept
        and "aes_kek_generation_source" in kept
        and "aes_key_generation_source" in kept
    )
    if not has_header:
        missing.append("header_key")

    has_mk = any(f"master_key_{i:02x}" in kept for i in range(6)) or (
        any(f"key_area_key_application_{i:02x}" in kept for i in (3, 4, 5))
        and any(f"titlekek_{i:02x}" in kept for i in (3, 4, 5))
    )
    if not has_mk:
        missing.append("master_key_00..05 (or key_area_key_application_03..05)")

    sanitized = "\n".join(f"{k} = {v}" for k, v in kept.items()) + ("\n" if kept else "")
    return sanitized, missing, warnings


def _read_keys_archive_or_file(kp: Path) -> Tuple[str, Optional[str]]:
    """Return (prod_keys_text, optional_title_keys_text) from a file or .zip."""
    if kp.suffix.lower() == ".zip":
        prod_txt: Optional[str] = None
        title_txt: Optional[str] = None
        with zipfile.ZipFile(kp, "r") as zf:
            for n in zf.namelist():
                bn = Path(n).name.lower()
                if bn == "prod.keys" and not n.endswith("/"):
                    prod_txt = zf.read(n).decode("utf-8", errors="ignore")
                elif bn == "title.keys" and not n.endswith("/"):
                    title_txt = zf.read(n).decode("utf-8", errors="ignore")
        if prod_txt is None:
            raise RuntimeError(f"No prod.keys found inside {kp.name}")
        return prod_txt, title_txt

    prod_txt = kp.read_text(encoding="utf-8", errors="ignore")
    sib_tk = kp.parent / "title.keys"
    title_txt = sib_tk.read_text(encoding="utf-8", errors="ignore") if sib_tk.is_file() else None
    return prod_txt, title_txt


def validate_keys_file(keys_path: str) -> Tuple[bool, str]:
    """Validate a prod.keys file (or ProdKeys*.zip) for MHGU v1.4.0 decryption."""
    raw = keys_path.strip().strip('"').strip("'")
    if not raw:
        return False, "No prod.keys selected."
    kp = Path(raw)
    if kp.is_dir() and (kp / "prod.keys").is_file():
        kp = kp / "prod.keys"
    if not kp.is_file():
        return False, f"Keys file not found: {kp}"
    try:
        prod_txt, _ = _read_keys_archive_or_file(kp)
    except Exception as exc:
        return False, str(exc)
    _, missing, warnings = sanitize_and_validate_prod_keys(prod_txt)
    if missing:
        return False, (
            f"prod.keys is missing required key(s): {', '.join(missing)}. "
            "Re-dump prod.keys from your Switch using Lockpick_RCM."
        )
    if warnings:
        return True, f"Keys OK (auto-cleaned {len(warnings)} malformed/unused key line(s))."
    return True, "Keys OK."


def inspect_dump(path_str: str) -> DumpInfo:
    raw = path_str.strip().strip('"').strip("'")
    if not raw:
        return DumpInfo(
            ok=False,
            source_path="",
            kind="missing",
            missing_items=["No game files selected"],
            instructions=(
                "Select your legally dumped MHGU v1.4.0 .nsp / .xci / .nsz file, "
                "a folder containing them (or exefs/ + romfs/), or a .zip archive."
            ),
        )
    p = Path(raw)
    if not p.exists():
        return DumpInfo(
            ok=False,
            source_path=str(p),
            kind="missing",
            missing_items=[f"Path not found: {p}"],
            instructions="Check the path and select an existing file or folder.",
        )

    # 1. Direct Switch package file (.nsp, .xci, .nsz)
    if p.is_file() and p.suffix.lower() in SWITCH_PKG_EXTS:
        siblings = _scan_switch_packages(p.parent)
        if p not in siblings:
            siblings.insert(0, p)
        base_pkg, upd_pkg, is_merged = _pair_switch_packages(siblings, selected=p)
        if not base_pkg and upd_pkg:
            return DumpInfo(
                ok=False,
                source_path=str(p),
                kind="nsz_nsp",
                upd_pkg=upd_pkg,
                missing_items=["Base game .nsp/.xci/.nsz (0100770008DD8000)"],
                instructions=(
                    "You selected only the v1.4.0 update package. Put the Base game file in the same folder "
                    "(or select a merged/super .nsp/.xci containing both Base + v1.4.0)."
                ),
            )
        ext_label = p.suffix.upper()
        if is_merged:
            msg = (
                f"Single {ext_label} selected (treated as merged Base + v1.4.0). "
                "Provide prod.keys below to extract & build."
            )
        else:
            msg = (
                f"Switch Base + v1.4.0 Update ({Path(base_pkg).suffix.upper()} + "
                f"{Path(upd_pkg).suffix.upper()}) auto-paired! Provide prod.keys below to extract & build."
            )
        return DumpInfo(
            ok=True,
            source_path=str(p),
            kind="nsz_nsp",
            base_pkg=base_pkg,
            upd_pkg=upd_pkg,
            instructions=msg,
        )

    # 2. .zip archive
    if p.is_file() and p.suffix.lower() == ".zip":
        try:
            with zipfile.ZipFile(p, "r") as zf:
                names = zf.namelist()
                main_entry = None
                has_romfs = False
                has_keys = False
                has_pkg = False
                for n in names:
                    nl = n.lower().replace("\\", "/")
                    if nl.endswith("/exefs/main") or nl == "exefs/main":
                        main_entry = n
                    if "/romfs/" in nl or nl.startswith("romfs/"):
                        has_romfs = True
                    if Path(nl).name == "prod.keys" and not nl.endswith("/"):
                        has_keys = True
                    if any(nl.endswith(ext) for ext in SWITCH_PKG_EXTS):
                        has_pkg = True

                if not main_entry and not has_romfs:
                    if has_keys:
                        return DumpInfo(
                            ok=False,
                            source_path=str(p),
                            kind="invalid",
                            missing_items=["This .zip contains prod.keys, not game files"],
                            instructions="Select this .zip in the 'Keys (for .nsp/.xci/.nsz)' field below, not Game Files.",
                        )
                    if has_pkg:
                        return DumpInfo(
                            ok=False,
                            source_path=str(p),
                            kind="invalid",
                            missing_items=[".zip contains .nsp/.xci/.nsz packages"],
                            instructions="Unzip the .nsp/.xci/.nsz file(s) first, then select the extracted file or folder.",
                        )

                missing = []
                build_id = ""
                if not main_entry:
                    missing.append("exefs/main inside .zip")
                else:
                    build_id = _read_nso_build_id(zf.read(main_entry)[:0x80])
                if not has_romfs:
                    missing.append("romfs/ directory inside .zip")
                if build_id and build_id != EXPECTED_BUILD_ID:
                    missing.append(
                        f"Wrong MHGU version (Build ID {build_id}, need v1.4.0 {EXPECTED_BUILD_ID})"
                    )
                if missing:
                    return DumpInfo(
                        ok=False,
                        source_path=str(p),
                        kind="zip",
                        build_id=build_id,
                        missing_items=missing,
                        instructions=(
                            "Your .zip must contain decrypted MHGU v1.4.0 exefs/ (main, sdk, subsdk*) "
                            "and romfs/ folders, or unzip it if it contains .nsp/.xci files."
                        ),
                    )
                return DumpInfo(
                    ok=True,
                    source_path=str(p),
                    kind="zip",
                    exefs_path=main_entry,
                    romfs_path="romfs/",
                    build_id=build_id,
                    romfs_count=sum(1 for n in names if "/romfs/" in n.lower().replace("\\", "/") or n.lower().startswith("romfs/")),
                    instructions="Valid MHGU v1.4.0 .zip detected. Ready to build.",
                )
        except Exception as exc:
            return DumpInfo(
                ok=False,
                source_path=str(p),
                kind="invalid",
                missing_items=[f"Unreadable .zip: {exc}"],
                instructions="The .zip archive appears corrupted or encrypted. Re-download or extract it manually.",
            )

    # 3. Directory (prefer valid extracted exefs/+romfs/, else check .nsp/.xci/.nsz)
    if p.is_dir():
        search_root = p.parent if p.name.lower() in ("exefs", "romfs") and (p.parent / "exefs" / "main").is_file() else p
        ex, ro = _find_exefs_romfs_in_dir(search_root)
        extracted_build_id = _read_nso_build_id((ex / "main").read_bytes()[:0x80]) if (ex and (ex / "main").is_file()) else ""
        if ex and ro and extracted_build_id == EXPECTED_BUILD_ID:
            try:
                romfs_count = sum(1 for _ in ro.rglob("*") if _.is_file())
            except OSError:
                romfs_count = 0
            if romfs_count > 0:
                return DumpInfo(
                    ok=True,
                    source_path=str(search_root),
                    kind="folder",
                    exefs_path=str(ex),
                    romfs_path=str(ro),
                    build_id=extracted_build_id,
                    romfs_count=romfs_count,
                    instructions=f"Valid MHGU v1.4.0 dump ({romfs_count:,} RomFS files). Ready to build.",
                )

        pkgs = _scan_switch_packages(p)
        if pkgs:
            base_pkg, upd_pkg, is_merged = _pair_switch_packages(pkgs)
            if not base_pkg and upd_pkg:
                return DumpInfo(
                    ok=False,
                    source_path=str(p),
                    kind="nsz_nsp",
                    upd_pkg=upd_pkg,
                    missing_items=["Base game .nsp/.xci/.nsz (0100770008DD8000)"],
                    instructions=(
                        "Found only the v1.4.0 update package. Put the Base game .nsp/.xci/.nsz in this folder too, "
                        "then select your prod.keys below."
                    ),
                )
            msg = (
                f"Single {Path(base_pkg).suffix.upper()} detected (treated as merged Base + v1.4.0). Provide prod.keys below."
                if is_merged
                else f"Switch Base + v1.4.0 Update ({Path(base_pkg).suffix.upper()} + {Path(upd_pkg).suffix.upper()}) detected. Provide prod.keys below."
            )
            return DumpInfo(
                ok=True,
                source_path=str(p),
                kind="nsz_nsp",
                base_pkg=base_pkg,
                upd_pkg=upd_pkg,
                instructions=msg,
            )

        missing = []
        build_id = extracted_build_id
        if not ex or not (ex / "main").is_file():
            missing.append("exefs/main")
        elif not build_id:
            missing.append("exefs/main is not a valid NSO0 binary (is it still encrypted?)")
        elif build_id != EXPECTED_BUILD_ID:
            missing.append(f"Wrong MHGU version (Build ID {build_id}, need v1.4.0 {EXPECTED_BUILD_ID})")
        romfs_count = 0
        if not ro or not ro.is_dir():
            missing.append("romfs/ folder")
        else:
            try:
                romfs_count = sum(1 for _ in ro.rglob("*") if _.is_file())
            except OSError:
                romfs_count = 0
            if romfs_count == 0:
                missing.append("romfs/ is empty")

        return DumpInfo(
            ok=False,
            source_path=str(p),
            kind="folder",
            exefs_path=str(ex) if ex else None,
            romfs_path=str(ro) if ro else None,
            build_id=build_id,
            romfs_count=romfs_count,
            missing_items=missing,
            instructions=(
                "Select a folder containing MHGU v1.4.0 .nsp/.xci/.nsz files OR decrypted exefs/ and romfs/ folders."
            ),
        )

    return DumpInfo(
        ok=False,
        source_path=str(p),
        kind="invalid",
        missing_items=[f"Unsupported file type '{p.suffix}' (expected .nsp, .xci, .nsz, .zip, or folder)"],
        instructions="Select an MHGU v1.4.0 .nsp / .xci / .nsz file, a .zip archive, or a folder.",
    )

def _bundled_tool_env() -> dict:
    env = os.environ.copy()
    if os.name != "nt":
        extra = [
            str(d) for d in (BASE_DIR / "tools" / "llvm" / "lib", BASE_DIR / "tools" / "python" / "lib")
            if d.is_dir()
        ]
        if extra:
            prev = env.get("LD_LIBRARY_PATH", "")
            env["LD_LIBRARY_PATH"] = ":".join(extra + ([prev] if prev else []))
    return env


def detect_toolchain() -> ToolchainInfo:
    ext = ".exe" if os.name == "nt" else ""
    bundled_py = BASE_DIR / "tools" / "python" / "bin" / ("python.exe" if os.name == "nt" else "python3")
    py_exe = str(bundled_py) if bundled_py.is_file() else sys.executable

    # 1. Bundled portable LLVM
    llvm_dir = BASE_DIR / "tools" / "llvm" / "bin"
    if (llvm_dir / f"clang{ext}").is_file() and (llvm_dir / f"ld.lld{ext}").is_file():
        return ToolchainInfo(
            ok=True,
            mode="bundled",
            clang=str(llvm_dir / f"clang{ext}"),
            lld=str(llvm_dir / f"ld.lld{ext}"),
            strip=str(llvm_dir / f"llvm-strip{ext}"),
            python=py_exe,
            detail=f"Bundled LLVM ({llvm_dir})",
        )

    # 2. System LLVM (native Windows or Linux)
    sys_clang = shutil.which("clang")
    sys_lld = shutil.which("ld.lld")
    sys_strip = shutil.which("llvm-strip") or ""
    if sys_clang and sys_lld:
        return ToolchainInfo(
            ok=True,
            mode="system",
            clang=sys_clang,
            lld=sys_lld,
            strip=sys_strip,
            python=py_exe,
            detail=f"System LLVM ({sys_clang})",
        )

    # 3. WSL2 fallback (common on Windows dev machines)
    if os.name == "nt" and shutil.which("wsl"):
        try:
            probe_script = (
                'SDK="$HOME/ps5/PS5_Vulkan/.deps/native/ps5-payload-sdk"\n'
                'PY="python3"\n'
                'if [ -x "$HOME/ps5/mhgu-ps5/.venv/bin/python" ] && "$HOME/ps5/mhgu-ps5/.venv/bin/python" -c "import lz4.block" 2>/dev/null; then\n'
                '  PY="$HOME/ps5/mhgu-ps5/.venv/bin/python"\n'
                'fi\n'
                'if [ -x "$SDK/bin/prospero-clang" ] && [ -x "$SDK/bin/ld.lld" ]; then\n'
                '  echo "OK|$SDK/bin/prospero-clang|$SDK/bin/ld.lld|$SDK/bin/llvm-strip|$PY"\n'
                'elif [ -x "$SDK/bin/prospero-clang" ] && [ -x "$SDK/bin/prospero-lld" ]; then\n'
                '  echo "OK|$SDK/bin/prospero-clang|$SDK/bin/prospero-lld|$SDK/bin/llvm-strip|$PY"\n'
                'elif command -v clang >/dev/null && command -v ld.lld >/dev/null; then\n'
                '  echo "OK|$(command -v clang)|$(command -v ld.lld)|$(command -v llvm-strip || true)|$PY"\n'
                'else\n'
                '  echo MISSING\n'
                'fi\n'
            )
            r = subprocess.run(
                ["wsl", "--", "bash"],
                input=probe_script.replace("\r\n", "\n").encode("utf-8"),
                capture_output=True,
                timeout=10,
            )
            stdout_txt = r.stdout.decode("utf-8", errors="replace")
            line = stdout_txt.strip().splitlines()[-1] if stdout_txt.strip() else ""
            if line.startswith("OK|"):
                _, c, l, s, py = (line.split("|") + ["", "", "", "", "python3"])[:5]
                return ToolchainInfo(
                    ok=True,
                    mode="wsl",
                    clang=c,
                    lld=l,
                    strip=s,
                    python=py or "python3",
                    detail=f"WSL2 LLVM ({c})",
                )
        except Exception:
            pass

    return ToolchainInfo(
        ok=False,
        mode="missing",
        detail="No clang + ld.lld compiler found",
        instructions=(
            "Install LLVM (https://github.com/llvm/llvm-project/releases — pick LLVM-*-win64.exe "
            "and check 'Add LLVM to PATH'), OR place portable clang.exe/ld.lld.exe/llvm-strip.exe "
            "inside tools/llvm/bin/, OR install WSL2 Ubuntu with clang + lld."
        ),
    )


def _to_wsl_path(win_path: Path) -> str:
    s = str(win_path.resolve()).replace("\\", "/")
    if len(s) >= 2 and s[1] == ":":
        return f"/mnt/{s[0].lower()}{s[2:]}"
    return s


def _verify_elf64_dyn(so_path: Path) -> Tuple[bool, str]:
    if not so_path.is_file():
        return False, "mhgugame.so was not created"
    sz = so_path.stat().st_size
    if sz < 64 or sz > MAX_MODULE_BYTES:
        return False, f"Invalid mhgugame.so size: {sz:,} bytes (limit 256 MiB)"
    with open(so_path, "rb") as fh:
        eh = fh.read(64)
    if eh[:4] != b"\x7fELF" or eh[4] != 2 or eh[5] != 1:
        return False, "Not a valid ELF64 little-endian binary"
    e_type, e_machine = struct.unpack_from("<HH", eh, 16)
    if e_type != 3 or e_machine != 62:
        return False, f"Expected ET_DYN (3) / EM_X86_64 (62), got type={e_type} machine={e_machine}"
    return True, f"ELF64 ET_DYN x86_64 OK ({sz / (1024*1024):.1f} MiB)"


def _resolve_nsz_hactool(need_nsz: bool = False) -> Tuple[Optional[str], Optional[str], str]:
    """Returns (nsz_cmd, hactool_cmd, mode) where mode is 'native', 'wsl', or 'missing'."""
    ext = ".exe" if os.name == "nt" else ""
    bundled_nsz = BASE_DIR / "tools" / f"nsz{ext}"
    bundled_hac = BASE_DIR / "tools" / f"hactool{ext}"
    nsz_local = str(bundled_nsz) if bundled_nsz.is_file() else shutil.which("nsz")
    hac_local = str(bundled_hac) if bundled_hac.is_file() else shutil.which("hactool")
    if hac_local and (not need_nsz or nsz_local):
        return nsz_local, hac_local, "native"
    if os.name == "nt" and shutil.which("wsl"):
        probe = (
            'NSZ=$(command -v nsz || ([ -x "$HOME/ps5/private-mhgu/.venv/bin/nsz" ] && echo "$HOME/ps5/private-mhgu/.venv/bin/nsz") || true)\n'
            'HAC=$(command -v hactool || ([ -x "$HOME/ps5/private-mhgu/tools/hactool" ] && echo "$HOME/ps5/private-mhgu/tools/hactool") || true)\n'
            'echo "$NSZ|$HAC"\n'
        )
        try:
            r = subprocess.run(
                ["wsl", "--", "bash"],
                input=probe.replace("\r\n", "\n").encode("utf-8"),
                capture_output=True,
                timeout=10,
                creationflags=_NO_WIN,
            )
            stdout_txt = r.stdout.decode("utf-8", errors="replace")
            parts = stdout_txt.strip().splitlines()[-1].split("|")
            if len(parts) == 2 and parts[1]:
                return parts[0] or None, parts[1], "wsl"
        except Exception:
            pass
    if hac_local:
        return nsz_local, hac_local, "native"
    return None, None, "missing"


def _extract_titlekeys_from_dirs(dirs: List[Path], out_file: Path, extra_title_keys: Optional[Path] = None) -> int:
    entries: List[str] = []
    if extra_title_keys and extra_title_keys.is_file():
        for line in extra_title_keys.read_text(encoding="utf-8", errors="ignore").lstrip("\ufeff").splitlines():
            s = line.split("#", 1)[0].split(";", 1)[0].strip()
            if "=" not in s:
                continue
            rk, tv = (x.strip().replace(" ", "").lower() for x in s.split("=", 1))
            if len(rk) == 32 and len(tv) == 32 and _is_hex_str(rk) and _is_hex_str(tv):
                entries.append(f"{rk}={tv}")
    for d in dirs:
        if not d.is_dir():
            continue
        for t in sorted(d.glob("*.tik")):
            data = t.read_bytes()
            if len(data) >= 0x2B0:
                rights_id = data[0x2A0:0x2B0].hex()
                title_key = data[0x180:0x190].hex()
                entries.append(f"{rights_id}={title_key}")
    if entries:
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_text("\n".join(dict.fromkeys(entries)) + "\n", encoding="utf-8")
    return len(entries)


def _run_hactool(cmd: List[str], env: dict, log_path: Path, cancel_ev: Optional[threading.Event] = None) -> str:
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=env,
        creationflags=_NO_WIN,
    )
    assert proc.stdout is not None
    chunks: List[str] = []
    for raw in proc.stdout:
        if cancel_ev and cancel_ev.is_set():
            proc.kill()
            raise RuntimeError("Cancelled by user")
        chunks.append(raw.decode("utf-8", errors="replace"))
    rc = proc.wait()
    out_txt = "".join(chunks)
    log_path.write_text(out_txt, encoding="utf-8", errors="replace")
    if rc != 0:
        tail = "\n".join(out_txt.splitlines()[-25:])
        raise RuntimeError(f"hactool failed (exit code {rc}):\n{tail}")
    return out_txt


def extract_nsz_nsp(
    dump: DumpInfo,
    keys_path: str,
    out_game_dir: Path,
    exefs_only: bool,
    log: LogFn,
    progress: ProgressFn,
    cancel_ev: Optional[threading.Event] = None,
) -> Path:
    if dump.kind != "nsz_nsp" or not dump.base_pkg:
        raise RuntimeError("Invalid Switch package dump info (select a .nsp, .xci, or .nsz file/folder).")
    resolved_keys = find_prod_keys(keys_path, dump.source_path)
    kp = Path(resolved_keys) if resolved_keys else None
    if not kp or not kp.is_file():
        raise RuntimeError(
            "Missing prod.keys! Select your prod.keys file (or ProdKeys*.zip) to decrypt Switch .nsp/.xci/.nsz packages."
        )

    base_p = Path(dump.base_pkg)
    upd_p = Path(dump.upd_pkg) if dump.upd_pkg else None
    need_nsz = base_p.suffix.lower() == ".nsz" or (upd_p is not None and upd_p.suffix.lower() == ".nsz")

    nsz_bin, hac_bin, mode = _resolve_nsz_hactool(need_nsz=need_nsz)
    if not hac_bin:
        raise RuntimeError(
            "hactool not found. Re-download the Helper or place hactool(.exe) in tools/."
        )
    if need_nsz and not nsz_bin:
        raise RuntimeError(
            "nsz not found (required to decompress .nsz files). "
            "Install nsz (`pip install nsz`) or decompress your .nsz to .nsp first."
        )

    out_game_dir.mkdir(parents=True, exist_ok=True)
    out_exefs = out_game_dir / "exefs"
    out_romfs = out_game_dir / "romfs"
    out_exefs.mkdir(parents=True, exist_ok=True)
    if not exefs_only:
        out_romfs.mkdir(parents=True, exist_ok=True)

    tmp_work = Path(tempfile.mkdtemp(prefix="mhgu_pkg_"))
    try:
        tmp_home = tmp_work / "home"
        switch_dir = tmp_home / ".switch"
        switch_dir.mkdir(parents=True, exist_ok=True)
        extra_tk: Optional[Path] = None

        # 1. Stage sanitized prod.keys (+ optional title.keys)
        raw_prod_txt, raw_title_txt = _read_keys_archive_or_file(kp)
        sanitized_prod, missing_keys, key_warnings = sanitize_and_validate_prod_keys(raw_prod_txt)
        if key_warnings:
            log(f"[extract] Note: skipped {len(key_warnings)} malformed/unused prod.keys line(s): {key_warnings[0]}")
        if missing_keys:
            raise RuntimeError(
                f"Your prod.keys is missing required key(s): {', '.join(missing_keys)}. "
                "Re-dump prod.keys from your Switch using Lockpick_RCM."
            )
        (switch_dir / "prod.keys").write_text(sanitized_prod, encoding="utf-8")
        if raw_title_txt:
            raw_tk_file = tmp_work / "user_title.keys"
            raw_tk_file.write_text(raw_title_txt, encoding="utf-8")
            extra_tk = raw_tk_file

        prod_keys = switch_dir / "prod.keys"

        if mode == "wsl" and need_nsz:
            progress(0.05, "Preparing NSZ/NSP extraction in WSL2...")
            log(f"[extract] Using WSL2 hactool ({hac_bin}) + nsz ({nsz_bin})")
            upd_wsl = _to_wsl_path(upd_p) if upd_p else ""
            wsl_script = f"""set -euo pipefail
WORK=$(mktemp -d "$HOME/.cache/mhgu_helper_ext_XXXXXX")
TMP_HOME="$WORK/home"
mkdir -p "$WORK/nsp" "$WORK/nca-base" "$WORK/nca-upd" "$TMP_HOME/.switch"
trap 'rm -rf "$WORK"' EXIT

PROD_KEYS='{_to_wsl_path(prod_keys)}'
BASE_PKG='{_to_wsl_path(base_p)}'
UPD_PKG='{upd_wsl}'
OUT_EXEFS='{_to_wsl_path(out_exefs)}'
OUT_ROMFS='{_to_wsl_path(out_romfs)}'
HAC='{hac_bin}'
NSZ='{nsz_bin or ""}'

cp -f "$PROD_KEYS" "$TMP_HOME/.switch/prod.keys"
echo "[extract] Decompressing NSZ -> NSP (fast WSL ext4 scratch)..."
if [[ -n "$UPD_PKG" ]]; then
    HOME="$TMP_HOME" "$NSZ" -D -t 4 -o "$WORK/nsp/" "$BASE_PKG" "$UPD_PKG" > "$WORK/nsz.log" 2>&1 || {{ tail -n 30 "$WORK/nsz.log" >&2; exit 1; }}
else
    HOME="$TMP_HOME" "$NSZ" -D -t 4 -o "$WORK/nsp/" "$BASE_PKG" > "$WORK/nsz.log" 2>&1 || {{ tail -n 30 "$WORK/nsz.log" >&2; exit 1; }}
fi
BASE_NSP=$(find "$WORK/nsp" -maxdepth 1 -iname '*0100770008DD8000*.nsp' | head -n1 || true)
UPD_NSP=$(find "$WORK/nsp" -maxdepth 1 -iname '*0100770008DD8800*.nsp' | head -n1 || true)
if [[ -z "$BASE_NSP" ]]; then BASE_NSP=$(ls -S "$WORK/nsp/"*.nsp | head -n1); fi
echo "[extract] Unpacking NSP -> NCAs..."
"$HAC" -t pfs0 -k "$PROD_KEYS" --disablekeywarns --outdir="$WORK/nca-base" "$BASE_NSP" > "$WORK/nca-base.log" 2>&1
if [[ -n "$UPD_NSP" && "$UPD_NSP" != "$BASE_NSP" ]]; then
    "$HAC" -t pfs0 -k "$PROD_KEYS" --disablekeywarns --outdir="$WORK/nca-upd" "$UPD_NSP" > "$WORK/nca-upd.log" 2>&1
fi
python3 - "$WORK/nca-base" "$WORK/nca-upd" "$TMP_HOME/.switch/title.keys" <<'PY'
import glob, sys
out = []
for d in (sys.argv[1], sys.argv[2]):
    for t in sorted(glob.glob(f"{{d}}/*.tik")):
        data = open(t, "rb").read()
        if len(data) >= 0x2B0:
            out.append(f"{{data[0x2A0:0x2B0].hex()}}={{data[0x180:0x190].hex()}}")
if out:
    open(sys.argv[3], "w").write("\n".join(out) + "\n")
PY
BASE_PROG=$(ls -S "$WORK/nca-base/"*.nca | grep -v '\\.cnmt\\.nca$' | head -n1)
UPD_PROG=$(ls -S "$WORK/nca-upd/"*.nca 2>/dev/null | grep -v '\\.cnmt\\.nca$' | head -n1 || true)
ROMFS_ARG=""
if [[ "{1 if exefs_only else 0}" -eq 0 ]]; then ROMFS_ARG="--romfsdir=$OUT_ROMFS"; fi
if [[ -n "$UPD_PROG" ]]; then
    HOME="$TMP_HOME" "$HAC" -y -k "$PROD_KEYS" --disablekeywarns --basenca="$BASE_PROG" "$UPD_PROG" --exefsdir="$OUT_EXEFS" $ROMFS_ARG > "$WORK/extract.log" 2>&1 || {{ tail -n 30 "$WORK/extract.log" >&2; exit 1; }}
else
    HOME="$TMP_HOME" "$HAC" -y -k "$PROD_KEYS" --disablekeywarns "$BASE_PROG" --exefsdir="$OUT_EXEFS" $ROMFS_ARG > "$WORK/extract.log" 2>&1 || {{ tail -n 30 "$WORK/extract.log" >&2; exit 1; }}
fi
if grep -q "(FAIL)" "$WORK/extract.log"; then grep -n "(FAIL)" "$WORK/extract.log" | head -n 20 >&2; exit 1; fi
"""
            proc = subprocess.Popen(
                ["wsl", "--", "bash"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                bufsize=0,
                creationflags=_NO_WIN,
            )
            assert proc.stdin is not None and proc.stdout is not None
            proc.stdin.write(wsl_script.replace("\r\n", "\n").encode("utf-8"))
            proc.stdin.close()
            for raw_line in proc.stdout:
                if cancel_ev and cancel_ev.is_set():
                    proc.kill()
                    raise RuntimeError("Cancelled by user")
                line = raw_line.decode("utf-8", errors="replace").rstrip()
                if line:
                    log(line)
            rc = proc.wait()
            if rc != 0:
                raise RuntimeError(f"NSZ/NSP extraction failed (exit code {rc})")
        else:
            # Native cross-platform extraction using bundled/system hactool
            env = os.environ.copy()
            env["HOME"] = str(tmp_home)
            env["USERPROFILE"] = str(tmp_home)
            progress(0.05, f"Unpacking {base_p.suffix.upper()} with hactool...")
            log(f"[extract] Using native hactool ({hac_bin})")

            def _unpack_pkg(pkg_file: Path, out_nca_dir: Path, log_file: Path) -> None:
                out_nca_dir.mkdir(parents=True, exist_ok=True)
                ext = pkg_file.suffix.lower()
                if ext == ".nsz":
                    assert nsz_bin is not None
                    nsp_dir = tmp_work / ("nsp_" + out_nca_dir.name)
                    nsp_dir.mkdir(parents=True, exist_ok=True)
                    log(f"[extract] Decompressing {pkg_file.name} -> .nsp...")
                    _run_hactool([nsz_bin, "-D", "-t", "4", "-o", str(nsp_dir), str(pkg_file)], env, log_file, cancel_ev)
                    nsps = sorted(nsp_dir.glob("*.nsp"), key=lambda f: f.stat().st_size, reverse=True)
                    if not nsps:
                        raise RuntimeError(f"nsz produced no .nsp from {pkg_file.name}")
                    pkg_file = nsps[0]
                    ext = ".nsp"
                if ext == ".xci":
                    cmd = [hac_bin, "-t", "xci", "-k", str(prod_keys), "--disablekeywarns", f"--securedir={out_nca_dir}", str(pkg_file)]
                else:
                    cmd = [hac_bin, "-t", "pfs0", "-k", str(prod_keys), "--disablekeywarns", f"--outdir={out_nca_dir}", str(pkg_file)]
                _run_hactool(cmd, env, log_file, cancel_ev)

            nca_base_dir = tmp_work / "nca-base"
            nca_upd_dir = tmp_work / "nca-upd"
            _unpack_pkg(base_p, nca_base_dir, tmp_work / "nca-base.log")
            if upd_p and upd_p != base_p:
                _unpack_pkg(upd_p, nca_upd_dir, tmp_work / "nca-upd.log")

            tk_count = _extract_titlekeys_from_dirs(
                [nca_base_dir, nca_upd_dir],
                switch_dir / "title.keys",
                extra_title_keys=extra_tk,
            )
            if tk_count:
                log(f"[extract] Extracted {tk_count} titlekey(s) from tickets")

            def _program_ncas(d: Path) -> List[Path]:
                if not d.is_dir():
                    return []
                ncas = [
                    f for f in d.rglob("*.nca")
                    if f.is_file() and not f.name.lower().endswith(".cnmt.nca") and f.stat().st_size >= 1024 * 1024
                ]
                return sorted(ncas, key=lambda f: f.stat().st_size, reverse=True)

            base_ncas = _program_ncas(nca_base_dir)
            upd_ncas = _program_ncas(nca_upd_dir) if (upd_p and upd_p != base_p) else []
            if not base_ncas:
                raise RuntimeError(
                    f"No Program NCA found inside {base_p.name}. Is it a valid Switch .nsp/.xci and do your prod.keys match?"
                )

            cmd_extract = [hac_bin, "-y", "-k", str(prod_keys), "--disablekeywarns"]
            if upd_ncas:
                log(f"[extract] Merging Base ({base_ncas[0].name}) + Update ({upd_ncas[0].name})...")
                cmd_extract.extend([f"--basenca={base_ncas[0]}", str(upd_ncas[0])])
            elif len(base_ncas) >= 2 and base_ncas[1].stat().st_size >= 20 * 1024 * 1024:
                log(f"[extract] Merging single-package NCAs ({base_ncas[0].name} + {base_ncas[1].name})...")
                cmd_extract.extend([f"--basenca={base_ncas[0]}", str(base_ncas[1])])
            else:
                log(f"[extract] Extracting single Program NCA ({base_ncas[0].name})...")
                cmd_extract.append(str(base_ncas[0]))

            cmd_extract.append(f"--exefsdir={out_exefs}")
            if not exefs_only:
                cmd_extract.append(f"--romfsdir={out_romfs}")
            progress(0.10, "Extracting ExeFS..." if exefs_only else "Extracting ExeFS + RomFS (may take 1-2 min)...")
            extract_out = _run_hactool(cmd_extract, env, tmp_work / "extract.log", cancel_ev)
            if "(FAIL)" in extract_out:
                fails = "\n".join([l for l in extract_out.splitlines() if "(FAIL)" in l][:15])
                raise RuntimeError(f"hactool reported hash verification failure (bad dump or wrong keys):\n{fails}")
            if "Unable to match rights id to titlekey" in extract_out:
                raise RuntimeError("Missing titlekey for NCA decryption (verify your dump includes .tik or valid prod.keys).")
            log("[extract] Hash verification clean (zero FAIL entries).")

        main_bin = out_exefs / "main"
        if not main_bin.is_file():
            raise RuntimeError("Extraction completed but exefs/main is missing (bad dump or wrong prod.keys).")
        raw_hdr = main_bin.read_bytes()[:0x80]
        bid = _read_nso_build_id(raw_hdr)
        if bid != EXPECTED_BUILD_ID:
            if not upd_p:
                raise RuntimeError(
                    f"Extracted exefs/main Build ID {bid} is NOT v1.4.0 ({EXPECTED_BUILD_ID}). "
                    "It looks like you selected only the Base game without the v1.4.0 update!"
                )
            raise RuntimeError(
                f"Extracted exefs/main Build ID {bid} does not match MHGU v1.4.0 ({EXPECTED_BUILD_ID})."
            )
        sha = hashlib.sha256(main_bin.read_bytes()).hexdigest()
        if sha != EXPECTED_MAIN_SHA256:
            raise RuntimeError(f"Extracted exefs/main SHA-256 mismatch: {sha}")
        log(f"[extract] VERIFIED MHGU v1.4.0 exefs/main (Build ID {bid}, SHA-256 OK)")
        progress(0.18, "Extraction verified (MHGU v1.4.0)")
        return out_exefs
    finally:
        shutil.rmtree(tmp_work, ignore_errors=True)


def materialize_dump(
    dump: DumpInfo,
    keys_path: str,
    out_dir: Path,
    exefs_only: bool,
    log: LogFn,
    progress: ProgressFn,
    cancel_ev: Optional[threading.Event] = None,
) -> DumpInfo:
    """Ensure dump is an extracted folder with exefs/ (and romfs/ if not exefs_only), reusing cache."""
    if dump.kind == "folder":
        return dump

    ext_dir = out_dir / "extracted_game"
    cached_ex = ext_dir / "exefs"
    cached_ro = ext_dir / "romfs"
    ex_valid = (
        (cached_ex / "main").is_file()
        and (cached_ex / "sdk").is_file()
        and _read_nso_build_id((cached_ex / "main").read_bytes()[:0x80]) == EXPECTED_BUILD_ID
    )
    ro_valid = cached_ro.is_dir() and any(cached_ro.iterdir()) if cached_ro.is_dir() else False

    if ex_valid and (exefs_only or ro_valid):
        log(f"[extract] Reusing verified extracted game files in {ext_dir}")
        return DumpInfo(
            ok=True,
            source_path=str(ext_dir),
            kind="folder",
            exefs_path=str(cached_ex),
            romfs_path=str(cached_ro) if ro_valid else None,
            build_id=EXPECTED_BUILD_ID,
            instructions="Materialized from cache.",
        )

    if dump.kind == "nsz_nsp":
        extract_nsz_nsp(dump, keys_path, ext_dir, exefs_only=exefs_only, log=log, progress=progress, cancel_ev=cancel_ev)
        return DumpInfo(
            ok=True,
            source_path=str(ext_dir),
            kind="folder",
            exefs_path=str(cached_ex),
            romfs_path=str(cached_ro) if (not exefs_only and cached_ro.is_dir()) else None,
            build_id=EXPECTED_BUILD_ID,
            instructions="Extracted from Switch package.",
        )

    if dump.kind == "zip":
        progress(0.05, "Extracting game files from .zip...")
        log(f"[extract] Unpacking .zip -> {ext_dir}...")
        ext_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(dump.source_path, "r") as zf:
            for n in zf.namelist():
                nl = n.replace("\\", "/")
                if nl.endswith("/"):
                    continue
                low = nl.lower()
                rel_target: Optional[Path] = None
                idx_ex = low.find("exefs/")
                idx_ro = low.find("romfs/")
                if idx_ex >= 0:
                    rel_target = cached_ex / nl[idx_ex + len("exefs/"):]
                elif not exefs_only and idx_ro >= 0:
                    rel_target = cached_ro / nl[idx_ro + len("romfs/"):]
                if rel_target is not None:
                    rel_target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(n) as s, open(rel_target, "wb") as d:
                        shutil.copyfileobj(s, d)
        return DumpInfo(
            ok=True,
            source_path=str(ext_dir),
            kind="folder",
            exefs_path=str(cached_ex),
            romfs_path=str(cached_ro) if (not exefs_only and cached_ro.is_dir()) else None,
            build_id=EXPECTED_BUILD_ID,
            instructions="Extracted from .zip.",
        )

    return dump

def build_mhgugame_so(
    dump: DumpInfo,
    out_dir: Path,
    tc: ToolchainInfo,
    log: LogFn,
    progress: ProgressFn,
    cancel_ev: Optional[threading.Event] = None,
    keys_path: Optional[str] = None,
) -> Path:
    if not dump.ok:
        raise RuntimeError("Game dump is invalid. Fix the missing items shown in Step 1 first.")
    if not tc.ok:
        raise RuntimeError("No compiler toolchain found. Check Tools & Diagnostics for instructions.")

    out_dir.mkdir(parents=True, exist_ok=True)
    work = out_dir / "_build_tmp"
    gen_dir = work / "generated"
    obj_dir = work / "obj"
    out_so = out_dir / "mhgugame.so"

    if work.exists():
        shutil.rmtree(work)
    gen_dir.mkdir(parents=True)
    obj_dir.mkdir(parents=True)

    # Extract exefs/ if input is a .zip or raw Switch .nsz/.nsp folder
    if dump.kind == "nsz_nsp":
        exefs_dir = extract_nsz_nsp(
            dump,
            keys_path or "",
            work / "extracted_game",
            exefs_only=True,
            log=log,
            progress=progress,
            cancel_ev=cancel_ev,
        )
    elif dump.kind == "zip":
        progress(0.05, "Extracting exefs/ from .zip...")
        log("[build] Extracting exefs/ from archive...")
        exefs_dir = work / "exefs"
        exefs_dir.mkdir(parents=True)
        with zipfile.ZipFile(dump.source_path, "r") as zf:
            for n in zf.namelist():
                nl = n.replace("\\", "/")
                idx = nl.lower().find("exefs/")
                if idx >= 0 and not nl.endswith("/"):
                    rel = nl[idx + len("exefs/"):]
                    target = exefs_dir / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(n) as src, open(target, "wb") as dst:
                        shutil.copyfileobj(src, dst)
    else:
        exefs_dir = Path(dump.exefs_path or "")

    # Step A-C (WSL2 fast path): lift, compile, link & strip entirely on native ext4 scratch.
    if tc.mode == "wsl":
        gen_script = RECOMP_DIR / "tools" / "gen.py"
        hle_syms = RECOMP_DIR / "runtime" / "hle" / "hle_symbols.txt"
        entry_c = RECOMP_DIR / "tools" / "gamelib_entry.c"
        inc_dir = RECOMP_DIR / "runtime"
        if not gen_script.is_file():
            raise RuntimeError(f"Missing bundled lifter: {gen_script}")
        if not (exefs_dir / "sdk").is_file() or not (exefs_dir / "main").is_file():
            raise RuntimeError(f"Expected both exefs/sdk and exefs/main in {exefs_dir}")

        wsl_flags = (
            "-O2 -fno-strict-aliasing -ffp-contract=off -fno-math-errno "
            "-Wno-return-type -Wno-unused-label -Wno-parentheses-equality -Wno-unused-value "
            "-fvisibility=hidden -fPIC -march=znver2 -fno-omit-frame-pointer -D__PROSPERO__"
        )
        script_body = (
            "#!/usr/bin/env bash\n"
            "set -euo pipefail\n"
            'WSL_WORK=$(mktemp -d "$HOME/.cache/mhgu_helper_build_XXXXXX")\n'
            'trap \'rm -rf "$WSL_WORK"\' EXIT\n'
            'mkdir -p "$WSL_WORK/gen/sdk" "$WSL_WORK/gen/main" "$WSL_WORK/obj/sdk" "$WSL_WORK/obj/main"\n'
            f'PY_BIN="{tc.python or "python3"}"\n'
            f'CC_BIN="{tc.clang}"\n'
            f'LLD_BIN="{tc.lld}"\n'
            f'STRIP_BIN="{tc.strip or ""}"\n'
            f'GEN_PY="{_to_wsl_path(gen_script)}"\n'
            f'HLE_SYMS="{_to_wsl_path(hle_syms)}"\n'
            f'EXEFS_W="{_to_wsl_path(exefs_dir)}"\n'
            f'INC_W="{_to_wsl_path(inc_dir)}"\n'
            f'ENTRY_W="{_to_wsl_path(entry_c)}"\n'
            f'OUT_SO_W="{_to_wsl_path(out_so)}"\n'
            f'PLAIN_FLAGS="{wsl_flags}"\n'
            f'GID=\'"{GAMELIB_ID}"\'\n'
            'export CC_BIN INC_W PLAIN_FLAGS GID WSL_WORK\n'
            'echo "[build] Lifting sdk + main on fast WSL ext4 scratch..."\n'
            '"$PY_BIN" "$GEN_PY" sdk "$EXEFS_W/sdk" 0x02400000 "$WSL_WORK/gen/sdk" --hle "$HLE_SYMS"\n'
            '"$PY_BIN" "$GEN_PY" main "$EXEFS_W/main" 0x00200000 "$WSL_WORK/gen/main"\n'
            'compile_one() {\n'
            '    local f="$1"\n'
            '    local rel="${f#$WSL_WORK/gen/}"\n'
            '    # shellcheck disable=SC2086\n'
            '    "$CC_BIN" $PLAIN_FLAGS "-DGAMELIB_ID=$GID" -I"$INC_W" -c "$f" -o "$WSL_WORK/obj/${rel%.c}.o"\n'
            '}\n'
            'export -f compile_one\n'
            'TOTAL_C=$(find "$WSL_WORK/gen/main" "$WSL_WORK/gen/sdk" -name "*.c" | wc -l)\n'
            'echo "[build] Compiling $((TOTAL_C + 1)) C files in parallel (-march=znver2 -fPIC -O2)..."\n'
            'find "$WSL_WORK/gen/main" "$WSL_WORK/gen/sdk" -name "*.c" | sort | xargs -P"$(nproc)" -I{} bash -c \'compile_one "$1"\' _ {}\n'
            '# shellcheck disable=SC2086\n'
            '"$CC_BIN" $PLAIN_FLAGS "-DGAMELIB_ID=$GID" -I"$INC_W" -c "$ENTRY_W" -o "$WSL_WORK/obj/gamelib_entry.o"\n'
            'echo "[build] Linking mhgugame.so..."\n'
            'find "$WSL_WORK/obj" -name "*.o" | sort > "$WSL_WORK/objs.rsp"\n'
            '"$LLD_BIN" -shared -Bsymbolic -z max-page-size=16384 -z common-page-size=16384 --hash-style=sysv "@$WSL_WORK/objs.rsp" -o "$WSL_WORK/mhgugame.so"\n'
            'if [[ -n "$STRIP_BIN" && -x "$STRIP_BIN" ]]; then "$STRIP_BIN" --strip-unneeded "$WSL_WORK/mhgugame.so"; fi\n'
            'cp -f "$WSL_WORK/mhgugame.so" "$OUT_SO_W"\n'
        )
        progress(0.25, "Lifting, compiling & linking on WSL2 ext4...")
        proc = subprocess.Popen(
            ["wsl", "--", "bash"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            bufsize=0,
        )
        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write(script_body.encode("utf-8"))
        proc.stdin.close()
        for raw_line in proc.stdout:
            if cancel_ev and cancel_ev.is_set():
                proc.kill()
                raise RuntimeError("Cancelled by user")
            line = raw_line.decode("utf-8", errors="replace").rstrip()
            if line:
                log(line)
        rc = proc.wait()
        if rc != 0:
            raise RuntimeError(f"WSL2 build failed (exit code {rc})")
        ok, detail = _verify_elf64_dyn(out_so)
        if not ok:
            raise RuntimeError(f"Output verification failed: {detail}")
        log(f"[build] SUCCESS: {out_so} — {detail}")
        progress(0.95, detail)
        shutil.rmtree(work, ignore_errors=True)
        return out_so

    # Step A: Run gen.py (exact upstream args: sdk @ 0x02400000 + --hle, then main @ 0x00200000)
    progress(0.15, "Lifting ARM32 code to C (gen.py)...")
    log("[build] Running recomp/tools/gen.py (sdk + main)...")
    gen_script = RECOMP_DIR / "tools" / "gen.py"
    hle_syms = RECOMP_DIR / "runtime" / "hle" / "hle_symbols.txt"
    if not gen_script.is_file():
        raise RuntimeError(f"Missing bundled lifter: {gen_script}")
    if not (exefs_dir / "sdk").is_file() or not (exefs_dir / "main").is_file():
        raise RuntimeError(f"Expected both exefs/sdk and exefs/main in {exefs_dir}")

    (gen_dir / "sdk").mkdir(parents=True, exist_ok=True)
    (gen_dir / "main").mkdir(parents=True, exist_ok=True)
    gen_jobs = [
        ("sdk", exefs_dir / "sdk", "0x02400000", gen_dir / "sdk", ["--hle", str(hle_syms)]),
        ("main", exefs_dir / "main", "0x00200000", gen_dir / "main", []),
    ]
    for mod_name, nso_p, base_addr, out_sub, extra_args in gen_jobs:
        if tc.mode == "wsl":
            wsl_extra = []
            for a in extra_args:
                wsl_extra.append(_to_wsl_path(Path(a)) if Path(a).exists() else a)
            cmd = [
                "wsl", "--", tc.python or "python3",
                _to_wsl_path(gen_script), mod_name, _to_wsl_path(nso_p),
                base_addr, _to_wsl_path(out_sub), *wsl_extra,
            ]
        else:
            if getattr(sys, "frozen", False):
                cmd = [
                    sys.executable, "--run-gen", str(gen_script),
                    mod_name, str(nso_p), base_addr, str(out_sub), *extra_args,
                ]
            else:
                cmd = [
                    tc.python or sys.executable, str(gen_script),
                    mod_name, str(nso_p), base_addr, str(out_sub), *extra_args,
                ]
        r = subprocess.run(cmd, capture_output=True, text=True, env=_bundled_tool_env(), creationflags=_NO_WIN)
        if r.returncode != 0:
            err_txt = r.stderr[-1200:] or r.stdout[-1200:]
            if "No module named 'lz4'" in err_txt:
                err_txt += "\nInstall lz4 with: pip install lz4"
            raise RuntimeError(f"gen.py ({mod_name}) failed:\n{err_txt}")
        if r.stdout.strip():
            log(r.stdout.strip())

    # Step B: Compile generated C files + gamelib_entry.c
    c_files = sorted(gen_dir.rglob("*.c"))
    if not c_files:
        raise RuntimeError("gen.py produced no .c files")
    c_files.append(RECOMP_DIR / "tools" / "gamelib_entry.c")
    log(f"[build] Compiling {len(c_files)} C files (-march=znver2 -fPIC -O2)...")

    base_flags = [
        "-O2",
        "-fno-strict-aliasing",
        "-ffp-contract=off",
        "-fno-math-errno",
        "-Wno-return-type",
        "-Wno-unused-label",
        "-Wno-parentheses-equality",
        "-Wno-unused-value",
        "-fvisibility=hidden",
        "-fPIC",
        "-march=znver2",
        "-fno-omit-frame-pointer",
        "-D__PROSPERO__",
        f'-DGAMELIB_ID="{GAMELIB_ID}"',
    ]
    if tc.mode != "wsl":
        base_flags.extend(["--target=x86_64-unknown-none-elf", "-ffreestanding"])

    freestanding_inc = RECOMP_DIR / "include"
    inc_dir = RECOMP_DIR / "runtime"
    jobs = max(1, os.cpu_count() or 4)
    obj_files: List[Path] = []
    done = 0

    # Ensure bundled Linux LLVM finds its shared libraries under tools/llvm/lib
    sub_env = _bundled_tool_env() if os.name != "nt" and tc.mode == "bundled" else None

    def compile_one(src_path: Path) -> Path:
        if cancel_ev and cancel_ev.is_set():
            raise RuntimeError("Cancelled by user")
        if src_path.name == "gamelib_entry.c":
            out_obj = obj_dir / "gamelib_entry.o"
        else:
            rel = src_path.relative_to(gen_dir)
            out_obj = obj_dir / rel.with_suffix(".o")
        out_obj.parent.mkdir(parents=True, exist_ok=True)
        if tc.mode == "wsl":
            cc_cmd = [
                "wsl", "--", tc.clang, *base_flags,
                f"-I{_to_wsl_path(inc_dir)}",
                "-c", _to_wsl_path(src_path), "-o", _to_wsl_path(out_obj),
            ]
        else:
            cc_cmd = [
                tc.clang, *base_flags,
                f"-I{freestanding_inc}", f"-I{inc_dir}",
                "-c", str(src_path), "-o", str(out_obj),
            ]
        res = subprocess.run(cc_cmd, capture_output=True, text=True, env=sub_env, creationflags=_NO_WIN)
        if res.returncode != 0:
            raise RuntimeError(f"Compile failed ({src_path.name}):\n{res.stderr[-800:]}")
        return out_obj

    if tc.mode == "wsl":
        # Write a clean LF-terminated shell script using a bash array + exported fn (zero escaping issues).
        plain_flags = " ".join(f for f in base_flags if not f.startswith("-DGAMELIB_ID="))
        gen_w = _to_wsl_path(gen_dir)
        obj_w = _to_wsl_path(obj_dir)
        inc_w = _to_wsl_path(inc_dir)
        entry_w = _to_wsl_path(RECOMP_DIR / "tools" / "gamelib_entry.c")
        script_path = work / "compile_wsl.sh"
        script_body = (
            "#!/usr/bin/env bash\n"
            "set -euo pipefail\n"
            f'mkdir -p "{obj_w}/main" "{obj_w}/sdk"\n'
            f'CC_BIN="{tc.clang}"\n'
            f'GEN_W="{gen_w}"\n'
            f'OBJ_W="{obj_w}"\n'
            f'INC_W="{inc_w}"\n'
            f'PLAIN_FLAGS="{plain_flags}"\n'
            f'GID=\'"{GAMELIB_ID}"\'\n'
            'export CC_BIN GEN_W OBJ_W INC_W PLAIN_FLAGS GID\n'
            'compile_one() {\n'
            '    local f="$1"\n'
            '    local rel="${f#$GEN_W/}"\n'
            '    # shellcheck disable=SC2086\n'
            '    "$CC_BIN" $PLAIN_FLAGS "-DGAMELIB_ID=$GID" -I"$INC_W" -c "$f" -o "$OBJ_W/${rel%.c}.o"\n'
            '}\n'
            'export -f compile_one\n'
            'find "$GEN_W/main" "$GEN_W/sdk" -name "*.c" | sort | xargs -P"$(nproc)" -I{} bash -c \'compile_one "$1"\' _ {}\n'
            '# shellcheck disable=SC2086\n'
            f'"$CC_BIN" $PLAIN_FLAGS "-DGAMELIB_ID=$GID" -I"$INC_W" -c "{entry_w}" -o "$OBJ_W/gamelib_entry.o"\n'
        )
        script_path.write_bytes(script_body.encode("utf-8"))
        progress(0.45, f"Compiling {len(c_files)} C files in WSL2...")
        res = subprocess.run(["wsl", "--", "bash", _to_wsl_path(script_path)], capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(f"WSL2 compile failed:\n{res.stderr[-1200:]}")
        obj_files = sorted(obj_dir.rglob("*.o"))
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as ex:
            futs = [ex.submit(compile_one, f) for f in c_files]
            for fut in concurrent.futures.as_completed(futs):
                obj_files.append(fut.result())
                done += 1
                if done % 15 == 0 or done == len(c_files):
                    frac = 0.20 + 0.65 * (done / len(c_files))
                    progress(frac, f"Compiled {done}/{len(c_files)} C files...")
        obj_files.sort()

    # Step C: Link mhgugame.so
    progress(0.88, "Linking mhgugame.so...")
    log(f"[build] Linking {len(obj_files)} objects into mhgugame.so...")
    if tc.mode == "wsl":
        rsp = work / "objs.rsp"
        rsp.write_text("\n".join(_to_wsl_path(o) for o in obj_files), encoding="utf-8")
        link_cmd = [
            "wsl", "--", tc.lld, "-shared", "-Bsymbolic",
            "-z", "max-page-size=16384", "-z", "common-page-size=16384",
            "--hash-style=sysv",
            f"@{_to_wsl_path(rsp)}",
            "-o", _to_wsl_path(out_so),
        ]
        res = subprocess.run(link_cmd, capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(f"Link failed:\n{res.stderr[-1200:]}")
        if tc.strip:
            subprocess.run(["wsl", "--", tc.strip, "--strip-unneeded", _to_wsl_path(out_so)], check=False)
    else:
        rsp = work / "objs.rsp"
        rsp.write_text("\n".join(f'"{str(o).replace(os.sep, "/")}"' for o in obj_files), encoding="utf-8")
        link_cmd = [
            tc.lld, "-shared", "-Bsymbolic",
            "-z", "max-page-size=16384", "-z", "common-page-size=16384",
            "--hash-style=sysv",
            f"@{rsp}",
            "-o", str(out_so),
        ]
        res = subprocess.run(link_cmd, capture_output=True, text=True, env=sub_env, creationflags=_NO_WIN)
        if res.returncode != 0:
            raise RuntimeError(f"Link failed:\n{res.stderr[-1200:]}")
        if tc.strip:
            subprocess.run([tc.strip, "--strip-unneeded", str(out_so)], check=False, env=sub_env, creationflags=_NO_WIN)

    ok, detail = _verify_elf64_dyn(out_so)
    if not ok:
        raise RuntimeError(f"Output verification failed: {detail}")
    log(f"[build] SUCCESS: {out_so} — {detail}")
    progress(0.95, detail)
    shutil.rmtree(work, ignore_errors=True)
    return out_so


def write_mhgurecomp_ini(dest_path: Path, auto_res: bool = True, world_controls: bool = True) -> None:
    lines = [
        "[Graphics]",
        f"RenderResolution = {'Auto' if auto_res else '1080p'}",
        "MSAA = 2x",
        "AnisotropicFiltering = 16x",
        "",
        "[Input]",
        "ButtonIcons = PlayStation",
        "",
        "[Controls]",
        "MenuConfirm = Original",
        "TitleBackExit = Off",
        "",
    ]
    if world_controls:
        lines.extend([
            "[Actions]",
            "Enable = 1",
            "ManageMenus = 0",
            "SplitDashWeaponR = 1",
            "SprintSheathes = 1",
            "",
            "[Actions.Pad]",
            "Dash = pad:rshoulder | pad:lstick",
            "WeaponR = pad:rtrigger",
            "FieldZR = pad:ltrigger+pad:rtrigger",
            "TownRun = pad:rshoulder | pad:lstick",
            "",
        ])
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    dest_path.write_text("\n".join(lines), encoding="utf-8")


def load_mods_catalog() -> List[dict]:
    if not CATALOG_PATH.is_file():
        return []
    try:
        data = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
        return list(data.get("mods", []))
    except Exception:
        return []


def download_and_stage_mods(
    mod_ids: List[str],
    mods_out_dir: Path,
    log: LogFn,
    progress: ProgressFn,
    cancel_ev: Optional[threading.Event] = None,
) -> List[str]:
    catalog = {m["id"]: m for m in load_mods_catalog()}
    selected = [catalog[mid] for mid in mod_ids if mid in catalog]
    if not selected:
        return []

    dl_dir = mods_out_dir / "_downloads"
    dl_dir.mkdir(parents=True, exist_ok=True)
    staged: List[str] = []

    for idx, mod in enumerate(selected, 1):
        if cancel_ev and cancel_ev.is_set():
            break
        progress(idx / (len(selected) + 1), f"Fetching {mod['name']}...")
        archive = dl_dir / mod["filename"]
        if not archive.is_file() or archive.stat().st_size == 0:
            log(f"[mods] Downloading {mod['name']} from upstream...")
            req = urllib.request.Request(mod["url"], headers={"User-Agent": "Mozilla/5.0"})
            try:
                with urllib.request.urlopen(req, timeout=60) as resp, open(archive, "wb") as out:
                    shutil.copyfileobj(resp, out)
            except Exception as exc:
                log(f"[mods] SKIPPED {mod['name']}: {exc}")
                continue
        else:
            log(f"[mods] Using cached {mod['filename']}")

        target = mods_out_dir / mod["id"]
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True, exist_ok=True)

        if archive.suffix.lower() == ".zip":
            with zipfile.ZipFile(archive, "r") as zf:
                zf.extractall(target)
            staged.append(mod["id"])
            log(f"[mods] Staged {mod['id']}")
        elif archive.suffix.lower() == ".7z":
            sz_bin = shutil.which("7z") or (r"C:\Program Files\7-Zip\7z.exe" if os.path.isfile(r"C:\Program Files\7-Zip\7z.exe") else None)
            if not sz_bin:
                log(f"[mods] NEED 7-Zip to extract {mod['filename']} — saved to {archive}")
                continue
            r = subprocess.run([sz_bin, "x", "-y", f"-o{target}", str(archive)], capture_output=True, text=True)
            if r.returncode == 0:
                staged.append(mod["id"])
                log(f"[mods] Staged {mod['id']}")
            else:
                log(f"[mods] 7z extract failed for {mod['filename']}")

    # Write load_order.txt (native Cross-Confirm handles X/O swap automatically)
    order_file = mods_out_dir / "load_order.txt"
    order_file.write_text("\n".join(sorted(staged)) + ("\n" if staged else ""), encoding="utf-8")
    progress(1.0, f"Staged {len(staged)} mods")
    return staged


def test_ps5_ftp(host: str, port: int = 2121) -> Tuple[bool, str]:
    host = host.strip()
    if not host:
        return False, "Enter your PS5 IP address first."
    try:
        ftp = ftplib.FTP()
        ftp.connect(host, int(port), timeout=6)
        ftp.login()
        has_app = False
        has_save = False
        try:
            has_app = (ftp.size(f"/data/homebrew/{TITLE_ID}/eboot.bin") or 0) > 0
        except Exception:
            pass
        try:
            ftp.cwd("/data/mhgu/save")
            has_save = True
        except Exception:
            pass
        ftp.quit()
        app_txt = f"PPSA99888 app: {'INSTALLED' if has_app else 'not installed yet'}"
        save_txt = f"saves: {'found (will preserve)' if has_save else 'none'}"
        return True, f"Connected (FTP :{port}) — {app_txt}, {save_txt}."
    except Exception as exc:
        return (
            False,
            f"FTP failed on {host}:{port} ({exc}). "
            "Make sure ftpsrv (port 2121) or etaHEN FTP (port 1337) is running on your PS5.",
        )


def _ftp_mkdirs(ftp: ftplib.FTP, remote_dir: str) -> None:
    parts = [p for p in remote_dir.replace("\\", "/").split("/") if p]
    cur = ""
    for part in parts:
        cur += "/" + part
        try:
            ftp.mkd(cur)
        except Exception:
            pass


def ftp_export_save(host: str, port: int, dest_dir: Path, log: LogFn) -> Tuple[int, int]:
    """Download /data/mhgu/save/save_0/* (and friends-id.bin if present) over FTP."""
    host = host.strip()
    if not host:
        raise ValueError("Enter your PS5 IP address first.")
    dest_save0 = dest_dir / "save_0"
    dest_save0.mkdir(parents=True, exist_ok=True)
    count = 0
    total_bytes = 0
    with ftplib.FTP() as ftp:
        ftp.connect(host, int(port), timeout=15)
        ftp.login()
        try:
            entries = ftp.nlst("/data/mhgu/save/save_0")
        except Exception as exc:
            raise RuntimeError(f"Could not list /data/mhgu/save/save_0 on PS5: {exc}") from exc
        for entry in entries:
            name = entry.replace("\\", "/").rstrip("/").split("/")[-1]
            if not name or name in (".", ".."):
                continue
            remote = f"/data/mhgu/save/save_0/{name}"
            local = dest_save0 / name
            try:
                with local.open("wb") as fh:
                    ftp.retrbinary(f"RETR {remote}", fh.write)
                sz = local.stat().st_size
                count += 1
                total_bytes += sz
                log(f"[save-export] {name} ({sz:,} bytes)")
            except Exception as exc:
                log(f"[save-export] skipped {name}: {exc}")
        # Optional friends-id.bin
        try:
            fid_local = dest_dir / "friends-id.bin"
            with fid_local.open("wb") as fh:
                ftp.retrbinary("RETR /data/mhgu/save/friends-id.bin", fh.write)
            sz = fid_local.stat().st_size
            count += 1
            total_bytes += sz
            log(f"[save-export] friends-id.bin ({sz:,} bytes)")
        except Exception:
            fid_local = dest_dir / "friends-id.bin"
            if fid_local.exists() and fid_local.stat().st_size == 0:
                fid_local.unlink()
        # Optional /data/mhgu/save/backups/<ts>/*
        try:
            b_entries = ftp.nlst("/data/mhgu/save/backups")
        except Exception:
            b_entries = []
        for be in b_entries:
            sub = be.replace("\\", "/").rstrip("/").split("/")[-1]
            if not sub or sub in (".", ".."):
                continue
            remote_sub = f"/data/mhgu/save/backups/{sub}"
            try:
                sub_files = ftp.nlst(remote_sub)
            except Exception:
                continue
            local_sub = dest_dir / "backups" / sub
            local_sub.mkdir(parents=True, exist_ok=True)
            for sf in sub_files:
                sfn = sf.replace("\\", "/").rstrip("/").split("/")[-1]
                if not sfn or sfn in (".", ".."):
                    continue
                local_f = local_sub / sfn
                try:
                    with local_f.open("wb") as fh:
                        ftp.retrbinary(f"RETR {remote_sub}/{sfn}", fh.write)
                    sz = local_f.stat().st_size
                    count += 1
                    total_bytes += sz
                except Exception:
                    if local_f.exists() and local_f.stat().st_size == 0:
                        local_f.unlink()
            log(f"[save-export] backup {sub} exported")
    log(f"[save-export] DONE: {count} file(s), {total_bytes:,} bytes -> {dest_dir}")
    return count, total_bytes


def ftp_import_save(host: str, port: int, src_dir: Path, log: LogFn) -> Tuple[int, int]:
    """Upload save_0/ (or a folder containing 'system') to /data/mhgu/save/save_0/ over FTP."""
    host = host.strip()
    if not host:
        raise ValueError("Enter your PS5 IP address first.")
    src_save0 = src_dir / "save_0" if (src_dir / "save_0" / "system").is_file() else src_dir
    if not (src_save0 / "system").is_file():
        raise FileNotFoundError(f"No 'system' save file found in {src_dir} or {src_dir / 'save_0'}.")
    count = 0
    total_bytes = 0
    with ftplib.FTP() as ftp:
        ftp.connect(host, int(port), timeout=15)
        ftp.login()
        _ftp_mkdirs(ftp, "/data/mhgu/save/save_0")
        # Back up existing PS5 system save before overwriting
        try:
            buf = bytearray()
            ftp.retrbinary("RETR /data/mhgu/save/save_0/system", buf.extend)
            if buf:
                import io
                ftp.storbinary("STOR /data/mhgu/save/save_0/system.bak", io.BytesIO(bytes(buf)))
                log(f"[save-import] Backed up existing PS5 system -> system.bak ({len(buf):,} bytes)")
        except Exception:
            pass
        for item in sorted(src_save0.iterdir()):
            if not item.is_file():
                continue
            remote = f"/data/mhgu/save/save_0/{item.name}"
            with item.open("rb") as fh:
                ftp.storbinary(f"STOR {remote}", fh)
            sz = item.stat().st_size
            count += 1
            total_bytes += sz
            log(f"[save-import] Uploaded {item.name} ({sz:,} bytes)")
        fid = src_dir / "friends-id.bin"
        if src_save0 != src_dir and fid.is_file():
            with fid.open("rb") as fh:
                ftp.storbinary("STOR /data/mhgu/save/friends-id.bin", fh)
            sz = fid.stat().st_size
            count += 1
            total_bytes += sz
            log(f"[save-import] Uploaded friends-id.bin ({sz:,} bytes)")
    log(f"[save-import] DONE: {count} file(s), {total_bytes:,} bytes -> /data/mhgu/save/save_0/")
    return count, total_bytes


def deploy_ftp(
    host: str,
    port: int,
    mhgugame_so: Optional[Path],
    dump: Optional[DumpInfo],
    ini_path: Optional[Path],
    install_app_if_missing: bool,
    mods_dir: Optional[Path],
    log: LogFn,
    progress: ProgressFn,
    cancel_ev: Optional[threading.Event] = None,
) -> None:
    host = host.strip()
    if not host:
        raise RuntimeError("Enter your PS5 IP address first.")

    # Gather upload list: (local_path, remote_path)
    uploads: List[Tuple[Path, str]] = []
    param_last: List[Tuple[Path, str]] = []

    ftp_probe = ftplib.FTP()
    ftp_probe.connect(host, int(port), timeout=10)
    ftp_probe.login()
    app_exists = False
    try:
        app_exists = (ftp_probe.size(f"/data/homebrew/{TITLE_ID}/eboot.bin") or 0) > 0
    except Exception:
        pass
    ftp_probe.quit()

    if install_app_if_missing and not app_exists and APP_DIR.is_dir():
        log(f"[ftp] {TITLE_ID} not found on PS5 — including bundled zero-game-code app.")
        for fp in sorted(APP_DIR.rglob("*")):
            if fp.is_file():
                rel = fp.relative_to(APP_DIR).as_posix()
                dest = f"/data/homebrew/{TITLE_ID}/{rel}"
                if rel == "sce_sys/param.json":
                    param_last.append((fp, dest))
                else:
                    uploads.append((fp, dest))
    elif app_exists:
        log(f"[ftp] {TITLE_ID} already installed on PS5 (e.g., via ProsperoStore) — skipping app.")

    if mhgugame_so and mhgugame_so.is_file():
        uploads.append((mhgugame_so, "/data/mhgu/mhgugame.so"))
    if ini_path and ini_path.is_file():
        uploads.append((ini_path, "/data/mhgu/mhgurecomp.ini"))

    if dump and dump.ok and dump.kind == "folder":
        if dump.exefs_path:
            ex = Path(dump.exefs_path)
            for fp in sorted(ex.rglob("*")):
                if fp.is_file():
                    rel = fp.relative_to(ex).as_posix()
                    uploads.append((fp, f"/data/mhgu/exefs/{rel}"))
        if dump.romfs_path:
            ro = Path(dump.romfs_path)
            for fp in sorted(ro.rglob("*")):
                if fp.is_file():
                    rel = fp.relative_to(ro).as_posix()
                    uploads.append((fp, f"/data/mhgu/romfs/{rel}"))

    if mods_dir and mods_dir.is_dir():
        for fp in sorted(mods_dir.rglob("*")):
            if fp.is_file() and "_downloads" not in fp.parts:
                rel = fp.relative_to(mods_dir).as_posix()
                uploads.append((fp, f"/data/mhgu/mods/{rel}"))

    total = len(uploads) + len(param_last)
    if total == 0:
        raise RuntimeError("Nothing to upload.")

    log(f"[ftp] Uploading {total:,} files to {host}:{port} (4 threads, saves preserved)...")
    dirs_lock = threading.Lock()
    made_dirs: set[str] = set()
    counter_lock = threading.Lock()
    done = [0]
    skipped = [0]

    q: "queue.Queue[Tuple[Path, str]]" = queue.Queue()
    for item in uploads:
        q.put(item)

    def worker() -> None:
        ftp = ftplib.FTP()
        ftp.connect(host, int(port), timeout=30)
        ftp.login()
        try:
            while True:
                if cancel_ev and cancel_ev.is_set():
                    break
                try:
                    local_p, remote_p = q.get_nowait()
                except queue.Empty:
                    break
                rdir = remote_p.rsplit("/", 1)[0]
                with dirs_lock:
                    need_mk = rdir not in made_dirs
                    if need_mk:
                        made_dirs.add(rdir)
                if need_mk:
                    _ftp_mkdirs(ftp, rdir)
                local_sz = local_p.stat().st_size
                try:
                    remote_sz = ftp.size(remote_p)
                except Exception:
                    remote_sz = None
                if remote_sz == local_sz and not remote_p.endswith(("mhgugame.so", "mhgurecomp.ini", "load_order.txt")):
                    with counter_lock:
                        done[0] += 1
                        skipped[0] += 1
                    continue
                with open(local_p, "rb") as fh:
                    ftp.storbinary(f"STOR {remote_p}", fh, 262144)
                with counter_lock:
                    done[0] += 1
                    if done[0] % 50 == 0 or done[0] == len(uploads):
                        progress(done[0] / total, f"Uploaded {done[0]:,}/{total:,} ({skipped[0]:,} skipped)")
        finally:
            try:
                ftp.quit()
            except Exception:
                pass

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(min(4, len(uploads) or 1))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    # Upload param.json last so ShadowMountPlus detects the complete title folder cleanly.
    if param_last and not (cancel_ev and cancel_ev.is_set()):
        ftp = ftplib.FTP()
        ftp.connect(host, int(port), timeout=20)
        ftp.login()
        for local_p, remote_p in param_last:
            _ftp_mkdirs(ftp, remote_p.rsplit("/", 1)[0])
            with open(local_p, "rb") as fh:
                ftp.storbinary(f"STOR {remote_p}", fh, 65536)
        ftp.quit()

    progress(1.0, f"FTP deploy complete ({done[0]:,} files, {skipped[0]:,} unchanged skipped)")
    log(f"[ftp] DONE: {done[0]:,} processed, {skipped[0]:,} skipped. Saves untouched.")


def export_usb(
    dest_root: Path,
    mhgugame_so: Optional[Path],
    ini_path: Optional[Path],
    include_app: bool,
    mods_dir: Optional[Path],
    log: LogFn,
    progress: ProgressFn,
    dump: Optional[DumpInfo] = None,
) -> Path:
    dest_root.mkdir(parents=True, exist_ok=True)
    if include_app and APP_DIR.is_dir():
        progress(0.2, "Copying PPSA99888 app folder...")
        app_dest = dest_root / TITLE_ID
        if app_dest.exists():
            shutil.rmtree(app_dest)
        shutil.copytree(APP_DIR, app_dest)
        log(f"[usb] Copied {TITLE_ID}/ -> {app_dest}")

    mhgu_dest = dest_root / "mhgu"
    mhgu_dest.mkdir(parents=True, exist_ok=True)
    if mhgugame_so and mhgugame_so.is_file():
        progress(0.5, "Copying mhgugame.so...")
        shutil.copy2(mhgugame_so, mhgu_dest / "mhgugame.so")
        log(f"[usb] Copied mhgugame.so -> {mhgu_dest / 'mhgugame.so'}")
    if ini_path and ini_path.is_file():
        shutil.copy2(ini_path, mhgu_dest / "mhgurecomp.ini")
        log(f"[usb] Copied mhgurecomp.ini -> {mhgu_dest / 'mhgurecomp.ini'}")
    if mods_dir and mods_dir.is_dir():
        progress(0.75, "Copying staged mods...")
        mods_dest = mhgu_dest / "mods"
        if mods_dest.exists():
            shutil.rmtree(mods_dest)
        shutil.copytree(
            mods_dir,
            mods_dest,
            ignore=shutil.ignore_patterns("_downloads"),
        )

    if dump and dump.ok and dump.kind == "folder":
        if dump.exefs_path and Path(dump.exefs_path).is_dir():
            ex_dest = mhgu_dest / "exefs"
            if ex_dest.exists():
                shutil.rmtree(ex_dest)
            shutil.copytree(dump.exefs_path, ex_dest)
            log(f"[usb] Copied exefs/ -> {ex_dest}")
        if dump.romfs_path and Path(dump.romfs_path).is_dir():
            progress(0.85, "Copying romfs/ to USB staging (may take a few minutes)...")
            ro_dest = mhgu_dest / "romfs"
            if ro_dest.exists():
                shutil.rmtree(ro_dest)
            shutil.copytree(dump.romfs_path, ro_dest)
            log(f"[usb] Copied romfs/ -> {ro_dest}")

    readme = dest_root / "README_USB.txt"
    readme.write_text(
        f"MHGU for PS5 ({TITLE_ID}) — Offline USB Staging Folder\n"
        "======================================================\n\n"
        f"1. Copy '{TITLE_ID}/' to /data/homebrew/{TITLE_ID}/ on your PS5\n"
        "   (skip if you already installed it from ProsperoStore).\n"
        "2. Copy 'mhgu/' contents (mhgugame.so, mhgurecomp.ini, exefs/, romfs/, mods/)\n"
        "   into /data/mhgu/ on your PS5. Do NOT overwrite /data/mhgu/save/.\n"
        "3. Refresh/rescan ShadowMountPlus (or reboot) and launch MHGU from the home screen.\n",
        encoding="utf-8",
    )
    progress(1.0, f"USB staging ready: {dest_root}")
    log(f"[usb] DONE: {dest_root}")
    return dest_root
