#!/usr/bin/env python3
"""MHGU-PS5-Helper — Clean old-school Win32 utility for MHGU on PS5 (PPSA99888).

Zero external dependencies (Python 3 stdlib + native Win32 Tk/ttk).
Uses plain FTP (ftpsrv / etaHEN) with zero extra PS5 payloads required.
"""
from __future__ import annotations

import os
import runpy
import shutil
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk

import mhgu_core as core


class MhguHelperApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title(f"MHGU PS5 Helper v{core.HELPER_VERSION}  —  {core.TITLE_ID}")
        self.root.geometry("820x690")
        self.root.minsize(780, 620)
        self.root.configure(bg="#F0F0F0")

        style = ttk.Style(self.root)
        available = style.theme_names()
        if os.name == "nt" and "winnative" in available:
            style.theme_use("winnative")
        elif "clam" in available:
            style.theme_use("clam")

        style.configure(".", font=("Segoe UI", 9))
        style.configure("TLabelframe.Label", font=("Segoe UI", 9, "bold"))
        style.configure("Bold.TButton", font=("Segoe UI", 9, "bold"))

        self.cancel_ev = threading.Event()
        self.worker_busy = False
        self.out_dir = core.BASE_DIR / "output"
        self.mods_dir = self.out_dir / "mods"
        self.last_dump = core.DumpInfo(ok=False, source_path="", kind="missing")
        self.toolchain = core.detect_toolchain()

        # Tk variables
        self.var_dump_path = tk.StringVar()
        self.var_keys_path = tk.StringVar()
        self.var_dump_status = tk.StringVar(value="No game files selected yet.")
        self.var_auto_res = tk.BooleanVar(value=True)
        self.var_world_ctrl = tk.BooleanVar(value=True)
        self.var_install_app = tk.BooleanVar(value=True)
        self.var_preserve_saves = tk.BooleanVar(value=True)
        self.var_target_mode = tk.StringVar(value="ftp")
        self.var_ps5_ip = tk.StringVar()
        self.var_ps5_port = tk.StringVar(value="2121")
        self.var_ftp_status = tk.StringVar(value="Not tested. Requires ftpsrv (2121) or etaHEN FTP (1337).")
        self.var_usb_dir = tk.StringVar(value=str(self.out_dir / "usb_stage"))
        self.var_progress_txt = tk.StringVar(value="Ready.")
        self.var_save_status = tk.StringVar(value="No save selected.")
        self.mod_vars: dict[str, tk.BooleanVar] = {}

        self._build_ui()
        self._refresh_diagnostics()
        self._update_target_state()

    def _build_ui(self) -> None:
        # Classic compact Win32 header strip
        header = tk.Frame(self.root, bg="#E6E6E6", relief="groove", bd=1)
        header.pack(fill="x", padx=6, pady=(6, 4))
        tk.Label(
            header,
            text=f"Monster Hunter Generations Ultimate — PS5 Helper ({core.TITLE_ID})",
            font=("Segoe UI", 10, "bold"),
            bg="#E6E6E6",
            anchor="w",
        ).pack(side="left", padx=8, pady=5)
        tk.Label(
            header,
            text="Plain FTP / USB  •  Zero Extra Payloads",
            font=("Segoe UI", 8),
            fg="#444444",
            bg="#E6E6E6",
            anchor="e",
        ).pack(side="right", padx=8, pady=5)

        # Classic Win32 sunken status bar (pack before expanding notebook so it never clips)
        status_bar = tk.Frame(self.root, bg="#E8E8E8", relief="sunken", bd=1)
        status_bar.pack(fill="x", side="bottom", padx=6, pady=(2, 6))
        self.lbl_statusbar = tk.Label(
            status_bar,
            textvariable=self.var_progress_txt,
            font=("Segoe UI", 8),
            bg="#E8E8E8",
            anchor="w",
        )
        self.lbl_statusbar.pack(side="left", fill="x", expand=True, padx=6, pady=2)
        tk.Label(
            status_bar,
            text=f"v{core.HELPER_VERSION}",
            font=("Segoe UI", 8),
            fg="#555555",
            bg="#E8E8E8",
        ).pack(side="right", padx=6, pady=2)

        self.nb = ttk.Notebook(self.root)
        self.nb.pack(fill="both", expand=True, padx=6, pady=2)

        self.tab_setup = ttk.Frame(self.nb, padding=8)
        self.tab_mods = ttk.Frame(self.nb, padding=8)
        self.tab_diag = ttk.Frame(self.nb, padding=8)

        self.nb.add(self.tab_setup, text="  Setup & Build  ")
        self.nb.add(self.tab_mods, text="  Mods & Save  ")
        self.nb.add(self.tab_diag, text="  Tools & Diagnostics  ")

        self._build_setup_tab()
        self._build_mods_tab()
        self._build_diag_tab()

    def _build_setup_tab(self) -> None:
        # Group 1: Game Files
        g1 = ttk.LabelFrame(self.tab_setup, text=" 1. MHGU v1.4.0 Game Files (User Supplied) ", padding=8)
        g1.pack(fill="x", pady=(0, 6))

        row1 = ttk.Frame(g1)
        row1.pack(fill="x")
        ttk.Entry(row1, textvariable=self.var_dump_path).pack(side="left", fill="x", expand=True, padx=(0, 6))
        ttk.Button(row1, text="Browse Folder...", command=self._browse_dump_folder).pack(side="left", padx=(0, 4))
        ttk.Button(row1, text="Browse File (.nsp/.xci/.zip)...", command=self._browse_dump_zip).pack(side="left", padx=(0, 4))
        ttk.Button(row1, text="What's Needed?", command=self._show_dump_help).pack(side="left")

        row1k = ttk.Frame(g1)
        row1k.pack(fill="x", pady=(5, 0))
        tk.Label(row1k, text="Keys (for .nsp/.xci/.nsz):", font=("Segoe UI", 8), bg="#F0F0F0").pack(side="left", padx=(0, 6))
        ttk.Entry(row1k, textvariable=self.var_keys_path).pack(side="left", fill="x", expand=True, padx=(0, 6))
        ttk.Button(row1k, text="Browse prod.keys / .zip...", command=self._browse_keys_file).pack(side="left")

        self.lbl_dump_status = tk.Label(
            g1,
            textvariable=self.var_dump_status,
            font=("Segoe UI", 8),
            fg="#333333",
            bg="#F0F0F0",
            anchor="w",
            justify="left",
            wraplength=700,
        )
        self.lbl_dump_status.pack(fill="x", pady=(5, 0))

        # Group 2: Configuration
        g2 = ttk.LabelFrame(self.tab_setup, text=" 2. PS5 Configuration ", padding=8)
        g2.pack(fill="x", pady=(0, 6))

        grid2 = ttk.Frame(g2)
        grid2.pack(fill="x")
        ttk.Checkbutton(
            grid2, text="Auto-match PS5 output resolution (4K / 1440p / 1080p)", variable=self.var_auto_res
        ).grid(row=0, column=0, sticky="w", padx=(0, 18), pady=2)
        ttk.Checkbutton(
            grid2, text="World/Wilds weapon controls (R1/L3 Sprint+Sheathe, R2 Guard/Morph)", variable=self.var_world_ctrl
        ).grid(row=0, column=1, sticky="w", pady=2)
        ttk.Checkbutton(
            grid2, text="Install PPSA99888 app if missing (skip if ProsperoStore installed it)", variable=self.var_install_app
        ).grid(row=1, column=0, sticky="w", padx=(0, 18), pady=2)
        ttk.Checkbutton(
            grid2, text="Preserve existing PS5 saves (/data/mhgu/save/)", variable=self.var_preserve_saves, state="disabled"
        ).grid(row=1, column=1, sticky="w", pady=2)

        # Group 3: Target (FTP or USB)
        g3 = ttk.LabelFrame(self.tab_setup, text=" 3. Target (Bloat-less: Plain FTP or Offline USB) ", padding=8)
        g3.pack(fill="x", pady=(0, 6))

        r_ftp = ttk.Frame(g3)
        r_ftp.pack(fill="x", pady=(0, 3))
        ttk.Radiobutton(
            r_ftp,
            text="PS5 via FTP (ftpsrv / etaHEN):",
            variable=self.var_target_mode,
            value="ftp",
            command=self._update_target_state,
        ).pack(side="left")
        tk.Label(r_ftp, text="IP:", bg="#F0F0F0").pack(side="left", padx=(10, 3))
        self.ent_ip = ttk.Entry(r_ftp, textvariable=self.var_ps5_ip, width=16)
        self.ent_ip.pack(side="left")
        tk.Label(r_ftp, text="Port:", bg="#F0F0F0").pack(side="left", padx=(8, 3))
        self.ent_port = ttk.Entry(r_ftp, textvariable=self.var_ps5_port, width=6)
        self.ent_port.pack(side="left")
        self.btn_test_ftp = ttk.Button(r_ftp, text="Test Connection", command=self._on_test_ftp)
        self.btn_test_ftp.pack(side="left", padx=(8, 0))

        self.lbl_ftp_status = tk.Label(
            g3, textvariable=self.var_ftp_status, font=("Segoe UI", 8), fg="#444444", bg="#F0F0F0", anchor="w"
        )
        self.lbl_ftp_status.pack(fill="x", padx=(22, 0), pady=(0, 4))

        r_usb = ttk.Frame(g3)
        r_usb.pack(fill="x")
        ttk.Radiobutton(
            r_usb,
            text="Export to USB / Local Folder:",
            variable=self.var_target_mode,
            value="usb",
            command=self._update_target_state,
        ).pack(side="left")
        self.ent_usb = ttk.Entry(r_usb, textvariable=self.var_usb_dir)
        self.ent_usb.pack(side="left", fill="x", expand=True, padx=(8, 4))
        self.btn_usb_browse = ttk.Button(r_usb, text="Browse...", command=self._browse_usb_dir)
        self.btn_usb_browse.pack(side="left")

        # Actions + progress
        actions = ttk.Frame(self.tab_setup)
        actions.pack(fill="x", pady=(2, 4))
        self.btn_build = ttk.Button(actions, text="Build mhgugame.so", command=self._on_build_only)
        self.btn_build.pack(side="left", padx=(0, 6))
        self.btn_deploy = ttk.Button(actions, text="Deploy / Export", command=self._on_deploy_only)
        self.btn_deploy.pack(side="left", padx=(0, 6))
        self.btn_all = ttk.Button(actions, text="Build & Deploy All", style="Bold.TButton", command=self._on_build_and_deploy)
        self.btn_all.pack(side="left", padx=(0, 6))
        self.btn_cancel = ttk.Button(actions, text="Cancel", command=self._on_cancel, state="disabled")
        self.btn_cancel.pack(side="right")

        self.progress = ttk.Progressbar(self.tab_setup, orient="horizontal", mode="determinate", maximum=100)
        self.progress.pack(fill="x", pady=(0, 4))

        # Sunken monospace output log
        log_frame = ttk.LabelFrame(self.tab_setup, text=" Log ", padding=4)
        log_frame.pack(fill="both", expand=True)
        self.log_box = scrolledtext.ScrolledText(
            log_frame,
            height=9,
            font=("Consolas", 8),
            bg="#FFFFFF",
            fg="#111111",
            relief="sunken",
            bd=1,
            state="disabled",
            wrap="word",
        )
        self.log_box.pack(fill="both", expand=True)

    def _build_mods_tab(self) -> None:
        note = tk.Label(
            self.tab_mods,
            text=(
                "No mod binaries are bundled with this helper. Selected mods are downloaded directly from\n"
                "their official upstream GitHub / GameBanana pages and staged with a PS5-safe load_order.txt.\n"
                "Menus default to stock Circle=Confirm / Cross=Cancel; 'Confirm on Cross' is optional below."
            ),
            font=("Segoe UI", 8),
            fg="#333333",
            bg="#F0F0F0",
            justify="left",
            anchor="w",
        )
        note.pack(fill="x", pady=(0, 6))

        gf = ttk.LabelFrame(self.tab_mods, text=" Verified PS5-Compatible Mods ", padding=6)
        gf.pack(fill="both", expand=True, pady=(0, 6))

        canvas = tk.Canvas(gf, bg="#FFFFFF", highlightthickness=1, highlightbackground="#A0A0A0")
        sb = ttk.Scrollbar(gf, orient="vertical", command=canvas.yview)
        inner = tk.Frame(canvas, bg="#FFFFFF")
        inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        catalog = core.load_mods_catalog()
        for row_i, mod in enumerate(catalog):
            var = tk.BooleanVar(value=bool(mod.get("default", True)))
            self.mod_vars[mod["id"]] = var
            bg = "#FFFFFF" if row_i % 2 == 0 else "#F7F7F7"
            fr = tk.Frame(inner, bg=bg)
            fr.pack(fill="x", expand=True, padx=4, pady=2)
            cb = tk.Checkbutton(
                fr,
                text=f"{mod['name']}  [{mod['type']}, {mod['size_label']}]",
                variable=var,
                bg=bg,
                anchor="w",
                font=("Segoe UI", 9, "bold"),
            )
            cb.pack(fill="x", anchor="w")
            tk.Label(
                fr,
                text="     " + mod.get("description", ""),
                bg=bg,
                fg="#444444",
                font=("Segoe UI", 8),
                anchor="w",
            ).pack(fill="x", anchor="w")

        mod_btns = ttk.Frame(self.tab_mods)
        mod_btns.pack(fill="x", pady=(0, 6))
        ttk.Button(mod_btns, text="Select All", command=lambda: [v.set(True) for v in self.mod_vars.values()]).pack(side="left", padx=(0, 4))
        ttk.Button(mod_btns, text="Select None", command=lambda: [v.set(False) for v in self.mod_vars.values()]).pack(side="left", padx=(0, 10))
        self.btn_dl_mods = ttk.Button(mod_btns, text="Download & Stage Selected Mods", style="Bold.TButton", command=self._on_download_mods)
        self.btn_dl_mods.pack(side="left")

        gsave = ttk.LabelFrame(self.tab_mods, text=" Save Transfer (PS5 <-> PC / Switch) ", padding=8)
        gsave.pack(fill="x")
        sr = ttk.Frame(gsave)
        sr.pack(fill="x")
        ttk.Button(sr, text="Export Save from PS5...", command=self._on_export_save_ftp).pack(side="left", padx=(0, 6))
        ttk.Button(sr, text="Import Save to PS5...", command=self._on_import_save_ftp).pack(side="left", padx=(0, 6))
        ttk.Button(sr, text="Stage 'system' Locally...", command=self._on_import_save).pack(side="left", padx=(0, 8))
        tk.Label(sr, textvariable=self.var_save_status, bg="#F0F0F0", fg="#333333", font=("Segoe UI", 8), anchor="w").pack(side="left", fill="x", expand=True)

    def _build_diag_tab(self) -> None:
        gd = ttk.LabelFrame(self.tab_diag, text=" Required Components & Status ", padding=8)
        gd.pack(fill="both", expand=True, pady=(0, 6))

        self.diag_tree = ttk.Treeview(gd, columns=("status", "detail"), show="headings", height=10)
        self.diag_tree.heading("status", text="Status")
        self.diag_tree.heading("detail", text="Component / Details")
        self.diag_tree.column("status", width=110, anchor="center", stretch=False)
        self.diag_tree.column("detail", width=580, anchor="w")
        self.diag_tree.pack(fill="both", expand=True)

        self.diag_help = tk.Text(
            self.tab_diag,
            height=6,
            font=("Segoe UI", 8),
            bg="#FFFFFF",
            fg="#222222",
            relief="sunken",
            bd=1,
            wrap="word",
            state="disabled",
        )
        self.diag_help.pack(fill="x", pady=(0, 6))

        btns = ttk.Frame(self.tab_diag)
        btns.pack(fill="x")
        ttk.Button(btns, text="Refresh Checks", command=self._refresh_diagnostics).pack(side="left", padx=(0, 6))
        ttk.Button(btns, text="Open Output Folder", command=self._open_output_folder).pack(side="left", padx=(0, 6))
        ttk.Button(btns, text="Verify Staged App", command=self._verify_staged_app).pack(side="left")

    # ---- Helpers ----
    def _log(self, msg: str) -> None:
        def _append() -> None:
            self.log_box.configure(state="normal")
            self.log_box.insert("end", msg + "\n")
            self.log_box.see("end")
            self.log_box.configure(state="disabled")
        self.root.after(0, _append)

    def _set_progress(self, frac: float, text: str) -> None:
        def _upd() -> None:
            self.progress["value"] = max(0, min(100, int(frac * 100)))
            self.var_progress_txt.set(text)
        self.root.after(0, _upd)

    def _set_busy(self, busy: bool) -> None:
        self.worker_busy = busy
        state = "disabled" if busy else "normal"
        cancel_state = "normal" if busy else "disabled"
        def _upd() -> None:
            for b in (self.btn_build, self.btn_deploy, self.btn_all, self.btn_dl_mods, self.btn_test_ftp):
                b.configure(state=state)
            self.btn_cancel.configure(state=cancel_state)
        self.root.after(0, _upd)

    def _update_target_state(self) -> None:
        is_ftp = self.var_target_mode.get() == "ftp"
        ftp_st = "normal" if is_ftp else "disabled"
        usb_st = "disabled" if is_ftp else "normal"
        self.ent_ip.configure(state=ftp_st)
        self.ent_port.configure(state=ftp_st)
        self.btn_test_ftp.configure(state=ftp_st)
        self.ent_usb.configure(state=usb_st)
        self.btn_usb_browse.configure(state=usb_st)

    def _validate_dump(self, path_str: str) -> None:
        self.last_dump = core.inspect_dump(path_str)
        if self.last_dump.kind == "nsz_nsp" and not self.var_keys_path.get().strip():
            found_k = core.find_prod_keys("", path_str)
            if found_k:
                self.var_keys_path.set(found_k)
        if self.last_dump.ok:
            key_msg = ""
            if self.last_dump.kind == "nsz_nsp" and self.var_keys_path.get().strip():
                k_ok, k_info = core.validate_keys_file(self.var_keys_path.get())
                if not k_ok:
                    self.lbl_dump_status.configure(fg="#990000")
                    self.var_dump_status.set(f"Keys Invalid: {k_info}")
                    return
                key_msg = f"  ({k_info})"
            self.lbl_dump_status.configure(fg="#006600")
            bid = f"  (Build ID: {self.last_dump.build_id})" if self.last_dump.build_id else ""
            self.var_dump_status.set(f"OK — {self.last_dump.instructions}{bid}{key_msg}")
        else:
            self.lbl_dump_status.configure(fg="#990000")
            missing = "; ".join(self.last_dump.missing_items)
            self.var_dump_status.set(f"Missing/Invalid: {missing}  —  {self.last_dump.instructions}")

    def _browse_dump_folder(self) -> None:
        p = filedialog.askdirectory(title="Select MHGU v1.4.0 Folder (.nsp/.xci/.nsz or exefs/ + romfs/)")
        if p:
            self.var_dump_path.set(p)
            self._validate_dump(p)

    def _browse_dump_zip(self) -> None:
        p = filedialog.askopenfilename(
            title="Select MHGU v1.4.0 .nsp / .xci / .nsz / .zip",
            filetypes=[("Switch Game / Archive", "*.nsp *.xci *.nsz *.zip"), ("All files", "*.*")],
        )
        if p:
            self.var_dump_path.set(p)
            self._validate_dump(p)

    def _browse_keys_file(self) -> None:
        p = filedialog.askopenfilename(
            title="Select prod.keys or ProdKeys*.zip",
            filetypes=[("Keys / ZIP", "*.keys *.zip"), ("All files", "*.*")],
        )
        if p:
            self.var_keys_path.set(p)
            if self.var_dump_path.get().strip():
                self._validate_dump(self.var_dump_path.get())
            else:
                k_ok, k_info = core.validate_keys_file(p)
                self.lbl_dump_status.configure(fg="#006600" if k_ok else "#990000")
                self.var_dump_status.set(k_info)

    def _browse_usb_dir(self) -> None:
        p = filedialog.askdirectory(title="Select USB Drive or Local Staging Folder")
        if p:
            self.var_usb_dir.set(p)

    def _show_dump_help(self) -> None:
        messagebox.showinfo(
            "What's Needed for MHGU PS5",
            "Required game files (not included — supply your own legal dump):\n\n"
            "  • Monster Hunter Generations Ultimate v1.4.0 (Switch)\n"
            "  • Main Build ID: FB08F1D20FD1204FE7070672777F869B\n"
            "  • Decrypted exefs/ folder (main, sdk, subsdk*, main.npdm)\n"
            "  • Decrypted romfs/ folder (~35,500 files, ~11.5 GiB)\n\n"
            "Accepted formats:\n"
            "  • Switch .nsp / .xci / .nsz (Base + v1.4.0 Update, or merged v1.4.0) + prod.keys\n"
            "  • Extracted folder or .zip containing exefs/ and romfs/\n\n"
            "On PS5:\n"
            "  • Jailbroken PS5 with ShadowMountPlus (to register PPSA99888)\n"
            "  • For FTP deploy: ONLY ftpsrv (port 2121) or etaHEN FTP (port 1337).\n"
            "    No extra helper payloads are needed on the console.",
        )

    def _refresh_diagnostics(self) -> None:
        self.toolchain = core.detect_toolchain()
        for item in self.diag_tree.get_children():
            self.diag_tree.delete(item)

        tips = []
        gen_ok = (core.RECOMP_DIR / "tools" / "gen.py").is_file()
        self.diag_tree.insert("", "end", values=("OK" if gen_ok else "MISSING", f"Recompiler lifter: {core.RECOMP_DIR / 'tools' / 'gen.py'}"))
        if not gen_ok:
            tips.append("Recompiler lifter missing: re-unpack the complete MHGU-PS5-Helper archive.")

        eboot_p = core.APP_DIR / "eboot.bin"
        eboot_ok = eboot_p.is_file()
        eboot_sz = f"{eboot_p.stat().st_size / (1024*1024):.1f} MiB" if eboot_ok else "missing"
        self.diag_tree.insert("", "end", values=("OK" if eboot_ok else "MISSING", f"Zero-game-code PS5 app ({core.TITLE_ID}/eboot.bin): {eboot_sz}"))
        if not eboot_ok:
            tips.append("Bundled PPSA99888/eboot.bin is missing. Either re-unpack the helper or install from ProsperoStore.")

        libc_ok = (core.APP_DIR / "sce_module" / "libc.prx").is_file()
        self.diag_tree.insert("", "end", values=("OK" if libc_ok else "MISSING", f"PS5 runtime libc.prx: {'present' if libc_ok else 'missing'}"))

        self.diag_tree.insert("", "end", values=("OK" if self.toolchain.ok else "MISSING", f"Compiler toolchain: {self.toolchain.detail}"))
        if not self.toolchain.ok:
            tips.append("Compiler missing: " + self.toolchain.instructions)

        so_p = self.out_dir / "mhgugame.so"
        so_info = f"{so_p.stat().st_size / (1024*1024):.1f} MiB" if so_p.is_file() else "not built yet"
        self.diag_tree.insert("", "end", values=("READY" if so_p.is_file() else "PENDING", f"Built game module (output/mhgugame.so): {so_info}"))

        self.diag_help.configure(state="normal")
        self.diag_help.delete("1.0", "end")
        if tips:
            self.diag_help.insert("end", "What to fix:\n" + "\n".join(f"  • {t}" for t in tips))
        else:
            self.diag_help.insert(
                "end",
                "All required components are present.\n"
                "To deploy over FTP, run ftpsrv (port 2121) or etaHEN FTP (port 1337) on your PS5 — no extra payloads needed.",
            )
        self.diag_help.configure(state="disabled")

    def _open_output_folder(self) -> None:
        self.out_dir.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            os.startfile(str(self.out_dir))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(self.out_dir)])

    def _verify_staged_app(self) -> None:
        checks = [
            core.APP_DIR / "eboot.bin",
            core.APP_DIR / "sce_module" / "libc.prx",
            core.APP_DIR / "sce_sys" / "param.json",
            core.APP_DIR / "sce_sys" / "icon0.png",
        ]
        missing = [str(p.relative_to(core.BASE_DIR)) for p in checks if not p.is_file()]
        if missing:
            messagebox.showerror("App Verification Failed", "Missing files:\n" + "\n".join(missing))
        else:
            messagebox.showinfo(
                "App Verification OK",
                f"Bundled {core.TITLE_ID} app is complete and ready:\n"
                f"  eboot.bin: {(core.APP_DIR / 'eboot.bin').stat().st_size:,} bytes\n"
                f"  libc.prx: {(core.APP_DIR / 'sce_module' / 'libc.prx').stat().st_size:,} bytes",
            )

    def _on_test_ftp(self) -> None:
        ip = self.var_ps5_ip.get().strip()
        try:
            port = int(self.var_ps5_port.get().strip() or "2121")
        except ValueError:
            self.var_ftp_status.set("Invalid port number.")
            return
        self.var_ftp_status.set(f"Testing {ip}:{port}...")
        def run() -> None:
            ok, msg = core.test_ps5_ftp(ip, port)
            self.root.after(0, lambda: self.var_ftp_status.set(msg))
            self._log(f"[ftp-test] {msg}")
        threading.Thread(target=run, daemon=True).start()

    def _on_cancel(self) -> None:
        self.cancel_ev.set()
        self._log("[ui] Cancellation requested...")

    def _on_import_save(self) -> None:
        p = filedialog.askopenfilename(title="Select Switch / PC MHGU 'system' Save File")
        if not p:
            return
        dest = self.out_dir / "save" / "save_0"
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, dest)
        self.var_save_status.set(f"Staged to {dest} ({Path(p).stat().st_size:,} bytes)")
        self._log(f"[save] Staged save file -> {dest}")

    def _on_export_save_ftp(self) -> None:
        ip = self.var_ps5_ip.get().strip()
        if not ip:
            messagebox.showinfo("PS5 IP Required", "Enter your PS5 IP address on the Setup tab first.")
            return
        try:
            port = int(self.var_ps5_port.get().strip() or "2121")
        except ValueError:
            messagebox.showerror("Invalid Port", "Enter a valid FTP port number (default 2121).")
            return
        dest = filedialog.askdirectory(title="Select Folder to Save Exported PS5 Save (e.g. %APPDATA%\\MHGURecomp\\save)")
        if not dest:
            return
        self.var_save_status.set("Exporting save from PS5...")
        def run() -> None:
            try:
                cnt, sz = core.ftp_export_save(ip, port, Path(dest), self._log)
                self.root.after(0, lambda: self.var_save_status.set(f"Exported {cnt} file(s) ({sz:,} B) to {dest}"))
            except Exception as exc:
                self._log(f"[save-export] ERROR: {exc}")
                self.root.after(0, lambda: self.var_save_status.set(f"Export failed: {exc}"))
        self._run_bg(run)

    def _on_import_save_ftp(self) -> None:
        ip = self.var_ps5_ip.get().strip()
        if not ip:
            messagebox.showinfo("PS5 IP Required", "Enter your PS5 IP address on the Setup tab first.")
            return
        try:
            port = int(self.var_ps5_port.get().strip() or "2121")
        except ValueError:
            messagebox.showerror("Invalid Port", "Enter a valid FTP port number (default 2121).")
            return
        src = filedialog.askdirectory(title="Select Save Folder (containing 'system' or 'save_0\\system')")
        if not src:
            return
        self.var_save_status.set("Importing save to PS5...")
        def run() -> None:
            try:
                cnt, sz = core.ftp_import_save(ip, port, Path(src), self._log)
                self.root.after(0, lambda: self.var_save_status.set(f"Imported {cnt} file(s) ({sz:,} B) to PS5"))
            except Exception as exc:
                self._log(f"[save-import] ERROR: {exc}")
                self.root.after(0, lambda: self.var_save_status.set(f"Import failed: {exc}"))
        self._run_bg(run)

    def _run_bg(self, fn) -> None:
        if self.worker_busy:
            return
        self.cancel_ev.clear()
        self._set_busy(True)
        def wrapper() -> None:
            try:
                fn()
            except Exception as exc:
                self._log(f"[ERROR] {exc}")
                self._set_progress(0, f"Error: {exc}")
                self.root.after(0, lambda e=str(exc): messagebox.showerror("MHGU PS5 Helper", e))
            finally:
                self._set_busy(False)
                self.root.after(0, self._refresh_diagnostics)
        threading.Thread(target=wrapper, daemon=True).start()

    def _on_build_only(self) -> None:
        self._validate_dump(self.var_dump_path.get())
        if not self.last_dump.ok:
            messagebox.showwarning("Game Files Missing", self.last_dump.instructions)
            return
        if not self.toolchain.ok:
            messagebox.showwarning("Compiler Missing", self.toolchain.instructions)
            return
        def job() -> None:
            ini = self.out_dir / "mhgurecomp.ini"
            core.write_mhgurecomp_ini(ini, self.var_auto_res.get(), self.var_world_ctrl.get())
            self._log(f"[config] Wrote {ini}")
            core.build_mhgugame_so(
                self.last_dump, self.out_dir, self.toolchain, self._log, self._set_progress,
                self.cancel_ev, keys_path=self.var_keys_path.get(),
            )
            self._set_progress(1.0, "Build complete — mhgugame.so ready.")
        self._run_bg(job)

    def _on_deploy_only(self) -> None:
        so_path = self.out_dir / "mhgugame.so"
        ini_path = self.out_dir / "mhgurecomp.ini"
        core.write_mhgurecomp_ini(ini_path, self.var_auto_res.get(), self.var_world_ctrl.get())
        keys_path = self.var_keys_path.get()
        if self.var_target_mode.get() == "usb":
            if self.var_dump_path.get().strip():
                self._validate_dump(self.var_dump_path.get())
            dump_arg = self.last_dump if self.last_dump.ok else None
            dest = Path(self.var_usb_dir.get().strip() or str(self.out_dir / "usb_stage"))
            def job_usb() -> None:
                mat = (
                    core.materialize_dump(dump_arg, keys_path, self.out_dir, exefs_only=False, log=self._log, progress=self._set_progress, cancel_ev=self.cancel_ev)
                    if dump_arg else None
                )
                core.export_usb(
                    dest,
                    so_path if so_path.is_file() else None,
                    ini_path,
                    self.var_install_app.get(),
                    self.mods_dir if self.mods_dir.is_dir() else None,
                    self._log,
                    self._set_progress,
                    dump=mat,
                )
            self._run_bg(job_usb)
        else:
            ip = self.var_ps5_ip.get().strip()
            try:
                port = int(self.var_ps5_port.get().strip() or "2121")
            except ValueError:
                messagebox.showwarning("Invalid Port", "Enter a valid FTP port (e.g. 2121 or 1337).")
                return
            if self.var_dump_path.get().strip():
                self._validate_dump(self.var_dump_path.get())
            dump_arg = self.last_dump if self.last_dump.ok else None
            def job_ftp() -> None:
                mat = (
                    core.materialize_dump(dump_arg, keys_path, self.out_dir, exefs_only=False, log=self._log, progress=self._set_progress, cancel_ev=self.cancel_ev)
                    if dump_arg else None
                )
                core.deploy_ftp(
                    ip, port,
                    so_path if so_path.is_file() else None,
                    mat,
                    ini_path,
                    self.var_install_app.get(),
                    self.mods_dir if self.mods_dir.is_dir() else None,
                    self._log,
                    self._set_progress,
                    self.cancel_ev,
                )
            self._run_bg(job_ftp)

    def _on_build_and_deploy(self) -> None:
        self._validate_dump(self.var_dump_path.get())
        if not self.last_dump.ok:
            messagebox.showwarning("Game Files Missing", self.last_dump.instructions)
            return
        if not self.toolchain.ok:
            messagebox.showwarning("Compiler Missing", self.toolchain.instructions)
            return
        mode = self.var_target_mode.get()
        ip = self.var_ps5_ip.get().strip()
        port = int(self.var_ps5_port.get().strip() or "2121") if mode == "ftp" else 2121
        usb_dest = Path(self.var_usb_dir.get().strip() or str(self.out_dir / "usb_stage"))
        keys_path = self.var_keys_path.get()
        def job() -> None:
            ini = self.out_dir / "mhgurecomp.ini"
            core.write_mhgurecomp_ini(ini, self.var_auto_res.get(), self.var_world_ctrl.get())
            mat = core.materialize_dump(
                self.last_dump, keys_path, self.out_dir, exefs_only=False,
                log=self._log, progress=self._set_progress, cancel_ev=self.cancel_ev,
            )
            if self.cancel_ev.is_set():
                return
            so_path = core.build_mhgugame_so(
                mat, self.out_dir, self.toolchain, self._log, self._set_progress,
                self.cancel_ev, keys_path=keys_path,
            )
            if self.cancel_ev.is_set():
                return
            if mode == "usb":
                core.export_usb(usb_dest, so_path, ini, self.var_install_app.get(), self.mods_dir if self.mods_dir.is_dir() else None, self._log, self._set_progress, dump=mat)
            else:
                core.deploy_ftp(ip, port, so_path, mat, ini, self.var_install_app.get(), self.mods_dir if self.mods_dir.is_dir() else None, self._log, self._set_progress, self.cancel_ev)
        self._run_bg(job)

    def _on_download_mods(self) -> None:
        selected = [mid for mid, var in self.mod_vars.items() if var.get()]
        if not selected:
            messagebox.showinfo("No Mods Selected", "Check one or more mods first.")
            return
        def job() -> None:
            staged = core.download_and_stage_mods(selected, self.mods_dir, self._log, self._set_progress, self.cancel_ev)
            self._log(f"[mods] Done — {len(staged)}/{len(selected)} mods staged in {self.mods_dir}")
        self._run_bg(job)


def main() -> int:
    # Frozen PyInstaller helper mode: execute bundled recomp/tools/gen.py in-process
    # so end-users do not need Python or lz4 installed separately.
    if len(sys.argv) >= 3 and sys.argv[1] == "--run-gen":
        script = sys.argv[2]
        script_dir = str(Path(script).resolve().parent)
        if script_dir not in sys.path:
            sys.path.insert(0, script_dir)
        sys.argv = [script, *sys.argv[3:]]
        runpy.run_path(script, run_name="__main__")
        return 0

    smoke = "--smoke-test" in sys.argv
    root = tk.Tk()
    app = MhguHelperApp(root)
    if smoke:
        # Cycle through all 3 tabs to verify zero Tk/Python errors, then exit cleanly.
        def cycle() -> None:
            app.nb.select(0)
            root.update_idletasks()
            app.nb.select(1)
            root.update_idletasks()
            app.nb.select(2)
            root.update_idletasks()
            print("GUI_SMOKE_TEST_OK")
            root.destroy()
        root.after(400, cycle)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
