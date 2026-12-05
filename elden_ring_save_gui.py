#!/usr/bin/env python3
"""Elden Ring Save Helper — Standalone Desktop GUI (Windows / Steam)."""

from __future__ import annotations

import ctypes
import os
import sys
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

import save_core as core


APP_TITLE = f"艾尔登法环存档急救工具 — App Ver. {core.SUPPORTED_APP_VERSION} (v{core.SUPPORTED_SAVE_VERSION})"


def enable_dpi_awareness() -> None:
    if os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def open_in_explorer(path: Path) -> None:
    if os.name == "nt":
        target = path if path.is_dir() else path.parent
        if target.exists():
            os.startfile(str(target))  # type: ignore[attr-defined]


class CustomNpcDialog(tk.Toplevel):
    """Simple dialog for advanced custom NPC flag repair."""

    def __init__(self, parent: tk.Widget) -> None:
        super().__init__(parent)
        self.title("高级：自定义 NPC 旗标修复")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.result: core.NpcFlags | None = None

        frame = ttk.Frame(self, padding=16)
        frame.pack(fill="both", expand=True)

        ttk.Label(
            frame,
            text="请输入已核实含义的 NPC 旗标 ID（0 - 999999）：",
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))

        self.name_var = tk.StringVar(value="自定义 NPC")
        self.friendly_var = tk.StringVar()
        self.hostile_var = tk.StringVar()
        self.dead_var = tk.StringVar()

        fields = [
            ("NPC 名称：", self.name_var),
            ("友善旗标 (Friendly)：", self.friendly_var),
            ("敌对旗标 (Hostile)：", self.hostile_var),
            ("死亡旗标 (Dead)：", self.dead_var),
        ]
        for idx, (label, var) in enumerate(fields, start=1):
            ttk.Label(frame, text=label).grid(row=idx, column=0, sticky="e", padx=(0, 8), pady=4)
            ttk.Entry(frame, textvariable=var, width=26).grid(row=idx, column=1, sticky="w", pady=4)

        btn_row = ttk.Frame(frame)
        btn_row.grid(row=len(fields) + 1, column=0, columnspan=2, sticky="e", pady=(12, 0))
        ttk.Button(btn_row, text="取消", command=self.destroy).pack(side="right", padx=(6, 0))
        ttk.Button(btn_row, text="确定并修复", command=self._on_ok).pack(side="right")

        self.update_idletasks()
        x = parent.winfo_rootx() + max(20, (parent.winfo_width() - self.winfo_width()) // 2)
        y = parent.winfo_rooty() + max(20, (parent.winfo_height() - self.winfo_height()) // 2)
        self.geometry(f"+{x}+{y}")

    def _on_ok(self) -> None:
        try:
            name = self.name_var.get().strip() or "custom"
            friendly = int(self.friendly_var.get().strip())
            hostile = int(self.hostile_var.get().strip())
            dead = int(self.dead_var.get().strip())
            if len({friendly, hostile, dead}) != 3 or any(
                not 0 <= val < 1_000_000 for val in (friendly, hostile, dead)
            ):
                raise ValueError("三个旗标必须互不相同，且位于 0 - 999999。")
        except ValueError as exc:
            messagebox.showerror("输入无效", str(exc), parent=self)
            return
        self.result = core.NpcFlags("custom", name, friendly, hostile, dead)
        self.destroy()


class EldenRingSaveApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("1020x760")
        self.minsize(900, 660)

        self.save_info: dict[str, Any] | None = None
        self.discovered_saves: list[Path] = []
        self.selected_slot: int | None = None
        self.npc_rows: list[dict[str, Any]] = []
        self.backup_rows: list[dict[str, Any]] = []
        self.game_running: bool = False

        self._configure_styles()
        self._build_ui()
        self.refresh_all(initial=True)
        self._poll_game_status()

    def _configure_styles(self) -> None:
        style = ttk.Style(self)
        available = style.theme_names()
        for preferred in ("vista", "xpnative", "clam"):
            if preferred in available:
                style.theme_use(preferred)
                break

        default_font = ("Microsoft YaHei UI", 9)
        bold_font = ("Microsoft YaHei UI", 9, "bold")
        title_font = ("Microsoft YaHei UI", 10, "bold")

        self.option_add("*Font", default_font)
        style.configure("TLabel", font=default_font)
        style.configure("TButton", font=default_font, padding=(10, 5))
        style.configure("Accent.TButton", font=bold_font, padding=(12, 6))
        style.configure("TLabelframe.Label", font=title_font)
        style.configure("Treeview", rowheight=26, font=default_font)
        style.configure("Treeview.Heading", font=bold_font)
        style.configure("StatusOk.TLabel", foreground="#157347", font=bold_font)
        style.configure("StatusWarn.TLabel", foreground="#B02A37", font=bold_font)
        style.configure("Muted.TLabel", foreground="#555555")

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        outer = ttk.Frame(self, padding=12)
        outer.pack(fill="both", expand=True)

        self._build_top_bar(outer)
        self._build_slots_panel(outer)
        self._build_tabs(outer)
        self._build_footer(outer)

    def _build_top_bar(self, parent: ttk.Frame) -> None:
        box = ttk.LabelFrame(parent, text="1. 存档位置与安全状态", padding=10)
        box.pack(fill="x", pady=(0, 8))

        row1 = ttk.Frame(box)
        row1.pack(fill="x")

        ttk.Label(row1, text="当前存档：").pack(side="left")
        self.save_path_var = tk.StringVar()
        self.save_combo = ttk.Combobox(
            row1, textvariable=self.save_path_var, state="readonly", width=70
        )
        self.save_combo.pack(side="left", fill="x", expand=True, padx=(4, 8))
        self.save_combo.bind("<<ComboboxSelected>>", self._on_save_selected)

        ttk.Button(row1, text="刷新", command=self.refresh_all).pack(side="left", padx=(0, 4))
        ttk.Button(row1, text="浏览其他存档...", command=self._browse_save).pack(
            side="left", padx=(0, 4)
        )
        ttk.Button(row1, text="打开目录", command=self._open_save_folder).pack(side="left")

        row2 = ttk.Frame(box)
        row2.pack(fill="x", pady=(8, 0))

        self.save_meta_var = tk.StringVar(value="正在扫描本机 Elden Ring 存档...")
        ttk.Label(row2, textvariable=self.save_meta_var, style="Muted.TLabel").pack(side="left")

        self.game_status_var = tk.StringVar(value="正在检测游戏进程...")
        self.game_status_label = ttk.Label(row2, textvariable=self.game_status_var)
        self.game_status_label.pack(side="right")

    def _build_slots_panel(self, parent: ttk.Frame) -> None:
        box = ttk.LabelFrame(parent, text="2. 角色槽位信息（点击选中要操作的角色）", padding=8)
        box.pack(fill="x", pady=(0, 8))

        header = ttk.Frame(box)
        header.pack(fill="x", pady=(0, 4))
        self.slot_count_var = tk.StringVar(value="共 0 个角色")
        ttk.Label(header, textvariable=self.slot_count_var).pack(side="left")

        self.show_empty_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            header,
            text="显示空槽位",
            variable=self.show_empty_var,
            command=self._populate_slots_table,
        ).pack(side="right")

        cols = ("slot", "name", "level", "runes", "version", "status")
        self.slot_tree = ttk.Treeview(
            box, columns=cols, show="headings", height=5, selectmode="browse"
        )
        headings = [
            ("slot", "槽位", 75, "center"),
            ("name", "角色名", 200, "w"),
            ("level", "等级", 80, "center"),
            ("runes", "当前持有卢恩", 150, "e"),
            ("version", "存档版本", 100, "center"),
            ("status", "状态 / 兼容性", 280, "w"),
        ]
        for col_id, title, width, anchor in headings:
            self.slot_tree.heading(col_id, text=title)
            self.slot_tree.column(col_id, width=width, anchor=anchor)

        self.slot_tree.tag_configure("supported", foreground="#111111")
        self.slot_tree.tag_configure("unsupported", foreground="#B02A37")
        self.slot_tree.tag_configure("empty", foreground="#888888")

        scroll = ttk.Scrollbar(box, orient="vertical", command=self.slot_tree.yview)
        self.slot_tree.configure(yscrollcommand=scroll.set)
        self.slot_tree.pack(side="left", fill="x", expand=True)
        scroll.pack(side="right", fill="y")
        self.slot_tree.bind("<<TreeviewSelect>>", self._on_slot_selected)

    def _build_tabs(self, parent: ttk.Frame) -> None:
        self.notebook = ttk.Notebook(parent)
        self.notebook.pack(fill="both", expand=True, pady=(0, 8))

        self._build_patches_tab()
        self._build_npc_tab()
        self._build_runes_tab()
        self._build_resign_tab()
        self._build_backup_tab()

    def _build_patches_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=14)
        self.notebook.add(tab, text=" 帕奇误杀重置 ")

        self.patches_char_var = tk.StringVar(value="请先在上方选择一个角色")
        ttk.Label(tab, textvariable=self.patches_char_var, font=("Microsoft YaHei UI", 10, "bold")).pack(
            anchor="w"
        )

        self.patches_status_var = tk.StringVar(value="当前帕奇状态：-")
        ttk.Label(tab, textvariable=self.patches_status_var, padding=(0, 6)).pack(anchor="w")

        guide = (
            "傻瓜式操作步骤：\n"
            "  1. 确保已完全退出游戏（右上角显示“游戏已关闭”）。\n"
            "  2. 点击下方“一键重置帕奇初遇”，工具会自动备份原存档并重置蒙流洞窟宝箱与帕奇状态。\n"
            "  3. 进入游戏前往蒙流洞窟开宝箱，将帕奇打到约半血时立即停手，等待投降台词并确认存活。\n"
            "  4. 退回标题画面并关闭游戏后，可点击“验证投降状态”确认已写入磁盘。"
        )
        ttk.Label(tab, text=guide, style="Muted.TLabel", justify="left").pack(
            anchor="w", pady=(4, 14)
        )

        btn_bar = ttk.Frame(tab)
        btn_bar.pack(anchor="w")
        self.btn_patches_reset = ttk.Button(
            btn_bar,
            text="一键重置帕奇初遇（自动备份）",
            style="Accent.TButton",
            command=lambda: self._run_patches_reset(export_only=False),
        )
        self.btn_patches_reset.pack(side="left", padx=(0, 8))

        self.btn_patches_verify = ttk.Button(
            btn_bar,
            text="验证投降状态（只读）",
            command=self._run_patches_verify,
        )
        self.btn_patches_verify.pack(side="left", padx=(0, 8))

        self.btn_patches_export = ttk.Button(
            btn_bar,
            text="另存为新文件（不覆盖原存档）",
            command=lambda: self._run_patches_reset(export_only=True),
        )
        self.btn_patches_export.pack(side="left")

        self.patches_detail_var = tk.StringVar(value="")
        ttk.Label(tab, textvariable=self.patches_detail_var, style="Muted.TLabel", padding=(0, 12)).pack(
            anchor="w"
        )

    def _build_npc_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=12)
        self.notebook.add(tab, text=" NPC 误伤敌对修复 ")

        top = ttk.Frame(tab)
        top.pack(fill="x", pady=(0, 6))

        ttk.Label(top, text="搜索 NPC：").pack(side="left")
        self.npc_search_var = tk.StringVar()
        self.npc_search_var.trace_add("write", lambda *_: self._filter_npc_table())
        ttk.Entry(top, textvariable=self.npc_search_var, width=26).pack(side="left", padx=(4, 12))

        self.npc_only_hostile_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            top,
            text="仅显示敌对/异常 NPC",
            variable=self.npc_only_hostile_var,
            command=self._filter_npc_table,
        ).pack(side="left")

        ttk.Button(
            top, text="高级：自定义旗标修复...", command=self._run_custom_npc_repair
        ).pack(side="right")

        tree_frame = ttk.Frame(tab)
        tree_frame.pack(fill="both", expand=True)

        cols = ("name", "state", "flags")
        self.npc_tree = ttk.Treeview(
            tree_frame, columns=cols, show="headings", height=7, selectmode="browse"
        )
        self.npc_tree.heading("name", text="NPC 名称")
        self.npc_tree.heading("state", text="当前状态")
        self.npc_tree.heading("flags", text="旗标 (友善 / 敌对 / 死亡)")
        self.npc_tree.column("name", width=360, anchor="w")
        self.npc_tree.column("state", width=220, anchor="center")
        self.npc_tree.column("flags", width=220, anchor="center")

        self.npc_tree.tag_configure("hostile", foreground="#B02A37")
        self.npc_tree.tag_configure("dead", foreground="#6C757D")
        self.npc_tree.tag_configure("friendly", foreground="#157347")
        self.npc_tree.tag_configure("inactive", foreground="#555555")

        scroll = ttk.Scrollbar(tree_frame, orient="vertical", command=self.npc_tree.yview)
        self.npc_tree.configure(yscrollcommand=scroll.set)
        self.npc_tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        bottom = ttk.Frame(tab)
        bottom.pack(fill="x", pady=(8, 0))
        ttk.Label(
            bottom,
            text="说明：仅修复仍然存活但误伤敌对的 NPC（不会复活已死亡 NPC，也不会改任务进度）。",
            style="Muted.TLabel",
        ).pack(side="left")

        self.btn_npc_export = ttk.Button(
            bottom,
            text="另存为新文件",
            command=lambda: self._run_selected_npc_repair(export_only=True),
        )
        self.btn_npc_export.pack(side="right", padx=(6, 0))

        self.btn_npc_repair = ttk.Button(
            bottom,
            text="一键修复选中 NPC（自动备份）",
            style="Accent.TButton",
            command=lambda: self._run_selected_npc_repair(export_only=False),
        )
        self.btn_npc_repair.pack(side="right")

    def _build_runes_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=14)
        self.notebook.add(tab, text=" 卢恩修改 ")

        self.runes_char_var = tk.StringVar(value="请先在上方选择一个角色")
        ttk.Label(tab, textvariable=self.runes_char_var, font=("Microsoft YaHei UI", 10, "bold")).pack(
            anchor="w"
        )

        self.runes_current_var = tk.StringVar(value="当前持有卢恩：-    |    历史累计卢恩（不修改）：-")
        ttk.Label(tab, textvariable=self.runes_current_var, padding=(0, 8)).pack(anchor="w")

        input_row = ttk.Frame(tab)
        input_row.pack(anchor="w", pady=(4, 8))
        ttk.Label(input_row, text="目标持有卢恩（0 - 999,999,999）：").pack(side="left")
        self.runes_input_var = tk.StringVar()
        ttk.Entry(input_row, textvariable=self.runes_input_var, width=22).pack(
            side="left", padx=(6, 10)
        )

        for label, delta_or_val, is_add in [
            ("+10万", 100_000, True),
            ("+100万", 1_000_000, True),
            ("设为 100万", 1_000_000, False),
            ("设为 1000万", 10_000_000, False),
        ]:
            ttk.Button(
                input_row,
                text=label,
                command=lambda v=delta_or_val, add=is_add: self._preset_runes(v, add),
            ).pack(side="left", padx=2)

        btn_row = ttk.Frame(tab)
        btn_row.pack(anchor="w", pady=(10, 0))
        self.btn_runes_apply = ttk.Button(
            btn_row,
            text="一键保存卢恩修改（自动备份）",
            style="Accent.TButton",
            command=lambda: self._run_rune_edit(export_only=False),
        )
        self.btn_runes_apply.pack(side="left", padx=(0, 8))

        self.btn_runes_export = ttk.Button(
            btn_row,
            text="另存为新文件（不覆盖原存档）",
            command=lambda: self._run_rune_edit(export_only=True),
        )
        self.btn_runes_export.pack(side="left")

        ttk.Label(
            tab,
            text="提示：只修改“当前持有卢恩”并重算槽位 MD5，不会改动等级、属性或累计卢恩记忆。",
            style="Muted.TLabel",
            padding=(0, 12),
        ).pack(anchor="w")

    def _build_resign_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=14)
        self.notebook.add(tab, text=" 存档重签名 ")

        self.resign_source_var = tk.StringVar(value="当前加载存档的内置 SteamID64：-")
        ttk.Label(tab, textvariable=self.resign_source_var, font=("Microsoft YaHei UI", 10, "bold")).pack(
            anchor="w", pady=(0, 8)
        )

        row = ttk.Frame(tab)
        row.pack(anchor="w", pady=(0, 10))
        ttk.Label(row, text="目标 SteamID64（默认自动识别本机账号）：").pack(side="left")
        self.target_steam_var = tk.StringVar()
        self.steam_combo = ttk.Combobox(row, textvariable=self.target_steam_var, width=28)
        self.steam_combo.pack(side="left", padx=(6, 0))

        ttk.Label(
            tab,
            text=(
                "用途：把下载的别人存档（任意版本，包括 250/252/262）转成你自己的 Steam 账号可用。\n"
                "安全机制：绝不覆盖来源文件，会让你选择另存路径，并自动重算全部 10 个槽位 + UserData10/11 的 MD5。"
            ),
            style="Muted.TLabel",
            justify="left",
        ).pack(anchor="w", pady=(0, 12))

        self.btn_resign = ttk.Button(
            tab,
            text="选择输出路径并一键重签名...",
            style="Accent.TButton",
            command=self._run_resign,
        )
        self.btn_resign.pack(anchor="w")

    def _build_backup_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=12)
        self.notebook.add(tab, text=" 备份与一键回滚 ")

        top = ttk.Frame(tab)
        top.pack(fill="x", pady=(0, 6))
        ttk.Button(
            top, text="立即手动备份当前存档", command=self._run_manual_backup
        ).pack(side="left", padx=(0, 6))
        ttk.Button(top, text="刷新备份列表", command=self._refresh_backups).pack(
            side="left", padx=(0, 6)
        )
        ttk.Button(top, text="打开备份根目录", command=self._open_backups_root).pack(side="left")

        tree_frame = ttk.Frame(tab)
        tree_frame.pack(fill="both", expand=True)

        cols = ("time", "category", "detail", "path")
        self.backup_tree = ttk.Treeview(
            tree_frame, columns=cols, show="headings", height=7, selectmode="browse"
        )
        self.backup_tree.heading("time", text="备份时间")
        self.backup_tree.heading("category", text="操作类型")
        self.backup_tree.heading("detail", text="角色 / 详情")
        self.backup_tree.heading("path", text="备份目录")
        self.backup_tree.column("time", width=155, anchor="center")
        self.backup_tree.column("category", width=120, anchor="center")
        self.backup_tree.column("detail", width=260, anchor="w")
        self.backup_tree.column("path", width=360, anchor="w")

        scroll = ttk.Scrollbar(tree_frame, orient="vertical", command=self.backup_tree.yview)
        self.backup_tree.configure(yscrollcommand=scroll.set)
        self.backup_tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        bottom = ttk.Frame(tab)
        bottom.pack(fill="x", pady=(8, 0))
        ttk.Label(
            bottom,
            text="一键回滚会自动核对 SHA-256 哈希，并同时恢复 ER0000.sl2 与 ER0000.sl2.bak。",
            style="Muted.TLabel",
        ).pack(side="left")

        self.btn_restore = ttk.Button(
            bottom,
            text="一键恢复选中备份",
            style="Accent.TButton",
            command=self._run_restore_backup,
        )
        self.btn_restore.pack(side="right")

    def _build_footer(self, parent: ttk.Frame) -> None:
        bar = ttk.Frame(parent)
        bar.pack(fill="x")
        self.footer_var = tk.StringVar(value="就绪。建议首次修改前暂时关闭 Steam 云同步。")
        ttk.Label(bar, textvariable=self.footer_var, style="Muted.TLabel").pack(side="left")

    # ------------------------------------------------------------------
    # Refresh & State Sync
    # ------------------------------------------------------------------

    def _poll_game_status(self) -> None:
        try:
            running = core.is_game_running()
        except core.SaveToolError:
            running = False
        self.game_running = running
        if running:
            self.game_status_var.set("● 检测到游戏正在运行，请先退出游戏！")
            self.game_status_label.configure(style="StatusWarn.TLabel")
        else:
            self.game_status_var.set("● 游戏已关闭（可安全操作）")
            self.game_status_label.configure(style="StatusOk.TLabel")
        self.after(3000, self._poll_game_status)

    def refresh_all(self, initial: bool = False) -> None:
        current_path = self.save_info["path"] if self.save_info else None
        self.discovered_saves = core.discover_local_saves()
        paths_str = [str(p) for p in self.discovered_saves]
        if current_path and str(current_path) not in paths_str and current_path.is_file():
            paths_str.append(str(current_path))
        self.save_combo["values"] = paths_str

        # Populate local SteamIDs for resign tab
        steam_ids = [str(sid) for sid in core.discover_local_steam_ids()]
        self.steam_combo["values"] = steam_ids
        if steam_ids and not self.target_steam_var.get():
            self.target_steam_var.set(steam_ids[0])

        target_to_load: Path | None = None
        if current_path and current_path.is_file():
            target_to_load = current_path
        elif self.discovered_saves:
            target_to_load = self.discovered_saves[0]

        if target_to_load is not None:
            self.save_path_var.set(str(target_to_load))
            self._load_save(target_to_load)
        else:
            self.save_info = None
            self.selected_slot = None
            self.save_path_var.set("")
            self.save_meta_var.set("未自动检测到本机存档，可点击“浏览其他存档...”手动选择 ER0000.sl2")
            self._populate_slots_table()
            self._update_slot_dependent_tabs()
            if not initial:
                self.footer_var.set("未在 %APPDATA%\\EldenRing 下找到 ER0000.sl2。")

        self._refresh_backups()

    def _on_save_selected(self, _event: Any = None) -> None:
        selected = self.save_path_var.get().strip()
        if selected:
            self._load_save(Path(selected))

    def _browse_save(self) -> None:
        initial_dir = core.elden_ring_root() or Path.home()
        chosen = filedialog.askopenfilename(
            title="选择艾尔登法环存档文件 (ER0000.sl2)",
            initialdir=str(initial_dir),
            filetypes=[("Elden Ring Save", "*.sl2"), ("All Files", "*.*")],
        )
        if not chosen:
            return
        path = Path(chosen).resolve()
        values = list(self.save_combo["values"])
        if str(path) not in values:
            values.append(str(path))
            self.save_combo["values"] = values
        self.save_path_var.set(str(path))
        self._load_save(path)

    def _open_save_folder(self) -> None:
        if self.save_info:
            open_in_explorer(self.save_info["path"])
        elif core.elden_ring_root():
            open_in_explorer(core.elden_ring_root())  # type: ignore[arg-type]

    def _load_save(self, path: Path) -> None:
        prev_slot = self.selected_slot
        try:
            self.save_info = core.inspect_save(path)
        except (core.SaveToolError, OSError) as exc:
            self.save_info = None
            self.selected_slot = None
            self.save_meta_var.set(f"加载失败：{exc}")
            self._populate_slots_table()
            self._update_slot_dependent_tabs()
            messagebox.showerror("加载存档失败", str(exc), parent=self)
            return

        info = self.save_info
        mode = "本机存档" if info["is_live"] else "外部存档（建议使用另存为/重签名）"
        bak = "存在 .bak" if info["has_bak"] else "缺少 .bak"
        md5 = "MD5 全部正常" if info["checksums_ok"] else f"MD5 异常: {', '.join(info['invalid_checksums'])}"
        sid = str(info["steam_id"]) if info["steam_id"] is not None else "未知"
        size_mb = info["size_bytes"] / 1024 / 1024
        self.save_meta_var.set(
            f"{mode} | SteamID: {sid} | {size_mb:.1f} MiB | 更新于 {info['modified_str']} | {bak} | {md5}"
        )
        self.resign_source_var.set(f"当前加载存档的内置 SteamID64：{sid}")

        self._populate_slots_table(prefer_slot=prev_slot)
        self._refresh_backups()
        self.footer_var.set(f"已加载存档：{path}")

    def _populate_slots_table(self, prefer_slot: int | None = None) -> None:
        self.slot_tree.delete(*self.slot_tree.get_children())
        if not self.save_info:
            self.slot_count_var.set("共 0 个角色")
            return

        slots = self.save_info["slots"]
        occupied_count = self.save_info["occupied_count"]
        supported_count = sum(1 for s in slots if s["supported"])
        self.slot_count_var.set(
            f"共检测到 {occupied_count} 个角色槽位（其中 {supported_count} 个支持当前版本直接修改）"
        )

        show_empty = self.show_empty_var.get()
        first_selectable: str | None = None
        preferred_iid: str | None = None

        for s in slots:
            if not s["occupied"] and not show_empty:
                continue
            iid = str(s["slot"])
            runes_text = f"{s['runes']:,}" if s["runes"] is not None else "-"
            ver_text = str(s["version"]) if s["occupied"] else "-"
            lvl_text = str(s["level"]) if s["occupied"] else "-"
            name_text = s["name"] if s["occupied"] else "(空)"
            tag = "supported" if s["supported"] else ("empty" if not s["occupied"] else "unsupported")
            status = s["status_text"] if s["supported"] or not s["occupied"] else s["unsupported_reason"]

            self.slot_tree.insert(
                "",
                "end",
                iid=iid,
                values=(f"Slot {s['slot']}", name_text, lvl_text, runes_text, ver_text, status),
                tags=(tag,),
            )
            if s["occupied"] and first_selectable is None:
                first_selectable = iid
            if s["supported"] and first_selectable and not slots[int(first_selectable)]["supported"]:
                first_selectable = iid
            if prefer_slot is not None and s["slot"] == prefer_slot:
                preferred_iid = iid

        target_iid = preferred_iid or first_selectable
        if target_iid is not None:
            self.slot_tree.selection_set(target_iid)
            self.slot_tree.focus(target_iid)
            self.selected_slot = int(target_iid)
        else:
            self.selected_slot = None
        self._update_slot_dependent_tabs()

    def _on_slot_selected(self, _event: Any = None) -> None:
        sel = self.slot_tree.selection()
        self.selected_slot = int(sel[0]) if sel else None
        self._update_slot_dependent_tabs()

    def _current_slot_entry(self) -> dict[str, Any] | None:
        if not self.save_info or self.selected_slot is None:
            return None
        return self.save_info["slots"][self.selected_slot]

    def _update_slot_dependent_tabs(self) -> None:
        entry = self._current_slot_entry()
        if not self.save_info or entry is None or not entry["occupied"]:
            self.patches_char_var.set("请先在上方选择一个已占用角色槽位")
            self.patches_status_var.set("当前帕奇状态：-")
            self.patches_detail_var.set("")
            self.runes_char_var.set("请先在上方选择一个已占用角色槽位")
            self.runes_current_var.set("当前持有卢恩：-    |    历史累计卢恩（不修改）：-")
            self.runes_input_var.set("")
            self.npc_rows = []
            self._filter_npc_table()
            return

        header = f"当前选中：Slot {entry['slot']} — {entry['name']}（Lv.{entry['level']}，版本 {entry['version']}）"
        self.patches_char_var.set(header)
        self.runes_char_var.set(header)

        if not entry["supported"]:
            reason = entry["unsupported_reason"]
            self.patches_status_var.set(f"无法修改：{reason}")
            self.patches_detail_var.set("提示：旧版本存档可切换到“存档重签名”标签页进行重签名。")
            self.runes_current_var.set(f"无法读取卢恩：{reason}")
            self.runes_input_var.set("")
            self.npc_rows = []
            self._filter_npc_table()
            return

        data = self.save_info["raw_data"]
        slot_idx = entry["slot"]

        # Update Patches tab
        try:
            pstat = core.inspect_patches_status(data, slot_idx)
            self.patches_status_var.set(f"当前帕奇状态：{pstat['summary']}")
            self.patches_detail_var.set(
                f"旗标详情：友善(3680)={pstat['friendly']} | 敌对(3681)={pstat['hostile']} | "
                f"初遇待触发(3682)={pstat['initial_wait']} | 死亡(3683)={pstat['dead']} | "
                f"Boss击杀(31000800)={pstat['boss_defeated']}"
            )
        except core.SaveToolError as exc:
            self.patches_status_var.set(f"读取失败：{exc}")
            self.patches_detail_var.set("")

        # Update Runes tab
        self.runes_current_var.set(
            f"当前持有卢恩：{entry['runes']:,}    |    历史累计卢恩（不修改）：{entry['runes_memory']:,}"
        )
        self.runes_input_var.set(str(entry["runes"]))

        # Update NPC tab
        try:
            self.npc_rows = core.inspect_all_npcs(data, slot_idx)
        except core.SaveToolError:
            self.npc_rows = []
        self._filter_npc_table()

    def _filter_npc_table(self) -> None:
        self.npc_tree.delete(*self.npc_tree.get_children())
        query = self.npc_search_var.get().strip().casefold()
        only_hostile = self.npc_only_hostile_var.get()
        for row in self.npc_rows:
            if only_hostile and row["state"] not in ("hostile", "inconsistent-friendly-and-hostile"):
                continue
            if query and query not in row["npc"].casefold() and query not in row["key"].casefold():
                continue
            tag = (
                "hostile"
                if row["state"] in ("hostile", "inconsistent-friendly-and-hostile")
                else ("dead" if row["state"] == "dead" else ("friendly" if row["state"] == "friendly" else "inactive"))
            )
            flags_str = f"{row['friendly_flag']} / {row['hostile_flag']} / {row['dead_flag']}"
            self.npc_tree.insert(
                "",
                "end",
                iid=row["key"],
                values=(row["npc"], row["state_cn"], flags_str),
                tags=(tag,),
            )

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def _require_supported_slot(self) -> tuple[dict[str, Any], int]:
        if not self.save_info:
            raise core.SaveToolError("请先加载一个 ER0000.sl2 存档。")
        entry = self._current_slot_entry()
        if entry is None or not entry["occupied"]:
            raise core.SaveToolError("请先在上方表格中选中一个角色槽位。")
        if not entry["supported"]:
            raise core.SaveToolError(f"当前槽位不支持修改：{entry['unsupported_reason']}")
        return self.save_info, entry["slot"]

    def _ask_export_path(self, default_name: str) -> Path | None:
        initial_dir = self.save_info["path"].parent if self.save_info else Path.home()
        chosen = filedialog.asksaveasfilename(
            title="选择另存为路径（不会覆盖原存档）",
            initialdir=str(initial_dir),
            initialfile=default_name,
            defaultextension=".sl2",
            filetypes=[("Elden Ring Save", "*.sl2"), ("All Files", "*.*")],
        )
        return Path(chosen).resolve() if chosen else None

    def _run_patches_reset(self, export_only: bool) -> None:
        try:
            info, slot_idx = self._require_supported_slot()
            save_path: Path = info["path"]
            if not export_only:
                core.require_game_closed()
                if not info["is_live"]:
                    raise core.SaveToolError(
                        "当前打开的是外部存档，原地覆盖仅支持本机 Steam 存档。\n请使用“另存为新文件”。"
                    )
                if not messagebox.askyesno(
                    "确认重置帕奇初遇",
                    f"即将为 Slot {slot_idx}（{info['slots'][slot_idx]['name']}）重置蒙流洞窟帕奇初遇。\n\n"
                    "工具会自动分别备份 ER0000.sl2 与 ER0000.sl2.bak 后再写入。\n确定继续吗？",
                    parent=self,
                ):
                    return

            candidate, report = core.build_patches_reset_candidate(info["raw_data"], slot_idx)
            if export_only:
                out_path = self._ask_export_path("ER0000_patches_reset.sl2")
                if not out_path:
                    return
                core.write_new_file(out_path, candidate)
                self.footer_var.set(f"已导出帕奇重置存档：{out_path}")
                messagebox.showinfo("导出成功", f"已生成独立修复文件（未修改原存档）：\n{out_path}", parent=self)
                return

            backup_dir = core.install_live_save(
                save_path,
                candidate,
                report,
                backup_category="PatchesEncounterResetBackups",
                report_filename="repair_report.json",
                candidate_filename="ER0000_patches_reset.sl2",
            )
            self._load_save(save_path)
            self.footer_var.set(f"帕奇初遇重置完成！备份目录：{backup_dir}")
            messagebox.showinfo(
                "修复完成",
                f"帕奇蒙流洞窟初遇已重置并校验通过！\n\n"
                f"备份目录：\n{backup_dir}\n\n"
                "现在可启动游戏前往蒙流洞窟开宝箱，打到约半血时立即停手等待投降。",
                parent=self,
            )
        except (core.SaveToolError, OSError) as exc:
            messagebox.showerror("操作未完成", str(exc), parent=self)

    def _run_patches_verify(self) -> None:
        try:
            info, slot_idx = self._require_supported_slot()
            pstat = core.inspect_patches_status(info["raw_data"], slot_idx)
            flags_lines = "\n".join(
                f"  旗标 {fid}: {str(pstat['post_surrender_flags'][fid]).lower()} "
                f"（期望 {str(expected).lower()}）"
                for fid, expected in core.PATCHES_POST_SURRENDER_FLAGS.items()
            )
            if pstat["is_post_surrender"]:
                messagebox.showinfo(
                    "验证成功",
                    f"验证成功：帕奇已存活并完成投降写回！\n\n{flags_lines}",
                    parent=self,
                )
            else:
                messagebox.showwarning(
                    "尚未完成投降写回",
                    f"当前状态：{pstat['summary']}\n\n{flags_lines}\n\n"
                    "若已在游戏内触发投降，请确认已退回标题画面并完全关闭游戏后点击“刷新”。",
                    parent=self,
                )
        except (core.SaveToolError, OSError) as exc:
            messagebox.showerror("验证失败", str(exc), parent=self)

    def _run_selected_npc_repair(self, export_only: bool) -> None:
        sel = self.npc_tree.selection()
        if not sel:
            messagebox.showwarning("未选择 NPC", "请先在列表中选中一个 NPC。", parent=self)
            return
        key = sel[0]
        row = next((r for r in self.npc_rows if r["key"] == key), None)
        if not row:
            return
        self._apply_npc_repair(row["npc_obj"], export_only=export_only)

    def _run_custom_npc_repair(self) -> None:
        try:
            self._require_supported_slot()
        except core.SaveToolError as exc:
            messagebox.showerror("无法操作", str(exc), parent=self)
            return
        dlg = CustomNpcDialog(self)
        self.wait_window(dlg)
        if dlg.result is not None:
            self._apply_npc_repair(dlg.result, export_only=False)

    def _apply_npc_repair(self, npc: core.NpcFlags, export_only: bool) -> None:
        try:
            info, slot_idx = self._require_supported_slot()
            save_path: Path = info["path"]
            if not export_only:
                core.require_game_closed()
                if not info["is_live"]:
                    raise core.SaveToolError("当前为外部存档，请使用“另存为新文件”。")

            candidate, report = core.build_npc_hostility_candidate(info["raw_data"], slot_idx, npc)
            if not report["changed"]:
                messagebox.showinfo("无需修复", f"{npc.name} 当前已经处于友善状态，未改动任何文件。", parent=self)
                return

            if export_only:
                out_path = self._ask_export_path(f"ER0000_{npc.key}_repaired.sl2")
                if not out_path:
                    return
                core.write_new_file(out_path, candidate)
                self.footer_var.set(f"已导出 NPC 修复存档：{out_path}")
                messagebox.showinfo("导出成功", f"已生成独立修复文件：\n{out_path}", parent=self)
                return

            if not messagebox.askyesno(
                "确认修复 NPC 敌对状态",
                f"即将把 Slot {slot_idx} 中的 {npc.name} 恢复为友善状态（保留所有任务进度）。\n"
                "工具会先自动备份原存档。确定继续吗？",
                parent=self,
            ):
                return

            backup_dir = core.install_live_save(
                save_path,
                candidate,
                report,
                backup_category="NpcHostilityRepairBackups",
                report_filename="npc_hostility_repair_report.json",
            )
            self._load_save(save_path)
            self.footer_var.set(f"已修复 {npc.name} 敌对状态！备份目录：{backup_dir}")
            messagebox.showinfo(
                "修复完成",
                f"{npc.name} 已恢复为友善状态！\n\n备份目录：\n{backup_dir}",
                parent=self,
            )
        except (core.SaveToolError, OSError) as exc:
            messagebox.showerror("操作未完成", str(exc), parent=self)

    def _preset_runes(self, value: int, is_add: bool) -> None:
        if is_add:
            try:
                cur = core.parse_rune_value(self.runes_input_var.get() or "0")
            except core.SaveToolError:
                cur = 0
            target = min(core.MAX_RUNES, cur + value)
        else:
            target = min(core.MAX_RUNES, value)
        self.runes_input_var.set(str(target))

    def _run_rune_edit(self, export_only: bool) -> None:
        try:
            info, slot_idx = self._require_supported_slot()
            save_path: Path = info["path"]
            target_runes = core.parse_rune_value(self.runes_input_var.get())
            if not export_only:
                core.require_game_closed()
                if not info["is_live"]:
                    raise core.SaveToolError("当前为外部存档，请使用“另存为新文件”。")

            candidate, report = core.build_rune_edit_candidate(info["raw_data"], slot_idx, target_runes)
            if not report["changed"]:
                messagebox.showinfo("无需修改", f"当前持有卢恩已经是 {target_runes:,}。", parent=self)
                return

            if export_only:
                out_path = self._ask_export_path("ER0000_runes.sl2")
                if not out_path:
                    return
                core.write_new_file(out_path, candidate)
                self.footer_var.set(f"已导出卢恩修改存档：{out_path}")
                messagebox.showinfo("导出成功", f"已生成独立存档文件：\n{out_path}", parent=self)
                return

            if not messagebox.askyesno(
                "确认修改卢恩",
                f"即将把 Slot {slot_idx}（{report['character']}）的当前持有卢恩\n"
                f"从 {report['old_runes']:,} 修改为 {report['new_runes']:,}。\n\n"
                "工具会自动备份原存档。确定继续吗？",
                parent=self,
            ):
                return

            backup_dir = core.install_live_save(
                save_path,
                candidate,
                report,
                backup_category="RuneEditorBackups",
                report_filename="rune_edit_report.json",
            )
            self._load_save(save_path)
            self.footer_var.set(f"卢恩修改完成：{report['old_runes']:,} -> {report['new_runes']:,}")
            messagebox.showinfo(
                "修改完成",
                f"卢恩已修改为 {report['new_runes']:,}！\n\n备份目录：\n{backup_dir}",
                parent=self,
            )
        except (core.SaveToolError, OSError) as exc:
            messagebox.showerror("操作未完成", str(exc), parent=self)

    def _run_resign(self) -> None:
        try:
            if not self.save_info:
                raise core.SaveToolError("请先加载要重签名的存档文件。")
            raw_sid = self.target_steam_var.get().strip()
            if not raw_sid.isdigit():
                raise core.SaveToolError("目标 SteamID64 必须是纯数字（例如 76561197960271872）。")
            target_sid = core.validate_steam_id(int(raw_sid))
            out_path = self._ask_export_path("ER0000_resigned.sl2")
            if not out_path:
                return
            report = core.resign_to_file(self.save_info["path"], out_path, target_sid)
            self.footer_var.set(f"重签名完成：{out_path}")
            messagebox.showinfo(
                "重签名成功",
                f"存档已成功重签名并校验通过！\n\n"
                f"原 SteamID64：{report['old_steamid64']}\n"
                f"新 SteamID64：{report['new_steamid64']}\n"
                f"替换位置数：{len(report['steamid_offsets'])}\n"
                f"输出文件：\n{report['output']}",
                parent=self,
            )
        except (core.SaveToolError, OSError) as exc:
            messagebox.showerror("重签名失败", str(exc), parent=self)

    def _refresh_backups(self) -> None:
        self.backup_tree.delete(*self.backup_tree.get_children())
        save_path = self.save_info["path"] if self.save_info else None
        self.backup_rows = core.list_backups(save_path)
        for idx, item in enumerate(self.backup_rows):
            self.backup_tree.insert(
                "",
                "end",
                iid=str(idx),
                values=(
                    item["created_at"],
                    item["category_label"],
                    item["detail"],
                    str(item["backup_dir"]),
                ),
            )

    def _open_backups_root(self) -> None:
        root = core.elden_ring_root()
        if root:
            open_in_explorer(root)

    def _run_manual_backup(self) -> None:
        try:
            if not self.save_info:
                raise core.SaveToolError("请先加载一个本机存档。")
            backup_dir = core.create_manual_backup(self.save_info["path"])
            self._refresh_backups()
            self.footer_var.set(f"手动备份完成：{backup_dir}")
            messagebox.showinfo("备份完成", f"已成功备份主档和 .bak：\n{backup_dir}", parent=self)
        except (core.SaveToolError, OSError) as exc:
            messagebox.showerror("备份失败", str(exc), parent=self)

    def _run_restore_backup(self) -> None:
        sel = self.backup_tree.selection()
        if not sel:
            messagebox.showwarning("未选择备份", "请先在列表中选中一条历史备份记录。", parent=self)
            return
        item = self.backup_rows[int(sel[0])]
        try:
            core.require_game_closed()
            target_save: Path | None = None
            if item["source"] and Path(item["source"]).parent.is_dir():
                target_save = Path(item["source"]).resolve()
            elif self.save_info and self.save_info["is_live"]:
                target_save = self.save_info["path"]
            if target_save is None:
                raise core.SaveToolError("无法确定要恢复的目标本机存档路径，请先在顶部加载本机存档。")

            if not messagebox.askyesno(
                "确认一键回滚",
                f"即将把以下备份恢复回本机存档目录：\n\n"
                f"备份时间：{item['created_at']}\n"
                f"备份类型：{item['category_label']}（{item['detail']}）\n"
                f"目标路径：{target_save}\n\n"
                "工具会先校验备份文件 SHA-256，再同时恢复 ER0000.sl2 与 ER0000.sl2.bak。\n确定继续吗？",
                parent=self,
            ):
                return

            backup_save = target_save.with_name("ER0000.sl2.bak")
            core.restore_backup_pair(
                target_save,
                backup_save,
                item["backup_dir"],
                expected_main_hash=item.get("source_sha256"),
                expected_bak_hash=item.get("source_bak_sha256"),
            )
            self._load_save(target_save)
            self.footer_var.set(f"已成功回滚至备份：{item['created_at']}")
            messagebox.showinfo("回滚成功", "已安全恢复 ER0000.sl2 与 ER0000.sl2.bak，并校验通过！", parent=self)
        except (core.SaveToolError, OSError) as exc:
            messagebox.showerror("回滚失败", str(exc), parent=self)


def main() -> int:
    enable_dpi_awareness()
    app = EldenRingSaveApp()
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
