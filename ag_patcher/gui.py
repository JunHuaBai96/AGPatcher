import contextlib
import ctypes
from dataclasses import asdict
import io
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, font as tkfont, messagebox, ttk
import webbrowser

from PIL import Image, ImageDraw, ImageFont, ImageTk

from ag_patcher import __version__, engine, fs_ops, versions

APP_TITLE = "AGPatcher by FlorichDev"

PALETTE = {
    "bg": "#0F1117",
    "card": "#161B22",
    "surface": "#21262D",
    "surface_hover": "#30363D",
    "border": "#30363D",
    "fg": "#E6EDF3",
    "muted": "#8B949E",
    "accent": "#238636",
    "accent_hover": "#2EA043",
    "ok": "#3FB950",
    "warn": "#D29922",
    "err": "#F85149",
    "info": "#58A6FF",
}

TITLES = {
    "ide": "Antigravity IDE",
    "manager": "Antigravity App (2.0)",
    "cli": "Antigravity CLI",
    "vscode": "VS Code Extension",
}

STATE_TEXT = {
    "patched": "Патч применён",
    "unpatched": "Патч не применён",
    "partial": "Применён частично",
    "unsupported": "Сборка не поддерживается",
    "missing": "Не найдено",
    "error": "Ошибка чтения",
}

STATE_LEVEL = {
    "patched": "ok",
    "unpatched": "warn",
    "partial": "warn",
    "unsupported": "err",
    "missing": "err",
    "error": "err",
}

FA_GLYPHS = {
    "patch": "\uf0ad",
    "check": "\uf002",
    "restore": "\uf0e2",
    "browse": "\uf07c",
    "update": "\uf021",
    "copy": "\uf0c5",
    "cli": "\uf120",
    "admin": "\uf3ed",
    "ok": "\uf058",
    "warn": "\uf071",
    "err": "\uf057",
    "muted": "\uf05a",
}


def _assets_dir() -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    cand = base / "assets"
    if cand.is_dir():
        return cand
    return Path(__file__).resolve().parent / "assets"


def _load_private_fonts(assets: Path) -> None:
    if sys.platform != "win32":
        return
    try:
        gdi = ctypes.windll.gdi32
        for name in ("Montserrat-Regular.ttf", "Montserrat-SemiBold.ttf", "Montserrat-Bold.ttf", "fa-solid-900.ttf"):
            p = assets / name
            if p.is_file():
                gdi.AddFontResourceExW(str(p), 0x10, 0)
    except Exception:
        pass


class _IconFactory:
    def __init__(self, assets: Path, scale: float):
        self.scale = scale
        self._fa_path = assets / "fa-solid-900.ttf"
        self._cache: dict[tuple[str, str, int], ImageTk.PhotoImage] = {}
        self._fonts: dict[int, ImageFont.FreeTypeFont] = {}

    def get(self, name: str, color: str, size: int = 14) -> ImageTk.PhotoImage | None:
        px = max(12, round(size * self.scale))
        key = (name, color, px)
        if key in self._cache:
            return self._cache[key]
        glyph = FA_GLYPHS.get(name)
        if not glyph or not self._fa_path.is_file():
            return None
        try:
            font = self._fonts.get(px)
            if font is None:
                font = ImageFont.truetype(str(self._fa_path), px)
                self._fonts[px] = font
            box = px + 4
            img = Image.new("RGBA", (box, box), (0, 0, 0, 0))
            draw = ImageDraw.Draw(img)
            draw.text((box / 2, box / 2), glyph, font=font, fill=color, anchor="mm")
            photo = ImageTk.PhotoImage(img)
            self._cache[key] = photo
            return photo
        except Exception:
            return None


class _LogStream(io.TextIOBase):
    def __init__(self, q: queue.Queue):
        self.q = q

    def write(self, text: str) -> int:
        if text:
            self.q.put(("log", text))
        return len(text)


class AppWindow:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.events: queue.Queue = queue.Queue()
        self.busy = False
        self.updating = False
        self.log_text = ""
        self.controls: list[ttk.Widget] = []
        self.assets = _assets_dir()
        self.scale = max(1.0, root.winfo_fpixels("1i") / 96)
        self.icons = _IconFactory(self.assets, self.scale)
        self.google_versions: dict[str, str] = {}
        self.last_results: dict[str, engine.TargetStatus] = {}
        self._action_buttons: list[ttk.Button] = []
        self._wrap_labels: list[ttk.Label] = []
        self._bar_cols = 0

        self._setup_window()
        self._setup_theme()
        self._build_ui()

        self.root.after(40, self._poll)
        self.root.after(60, self._startup_checks)

    def _apply_dark_titlebar(self) -> None:
        if sys.platform != "win32":
            return
        try:
            dwmapi = ctypes.windll.dwmapi
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
            dark = ctypes.c_int(1)
            for attr in (20, 19):
                dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(dark), ctypes.sizeof(dark))
            for attr, colorref in ((35, 0x0017110F), (36, 0x00F3EDE6), (34, 0x003D3630)):
                val = ctypes.c_int(colorref)
                dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val))
        except Exception:
            pass

    def _setup_window(self) -> None:
        self.root.title(APP_TITLE)
        self.root.configure(bg=PALETTE["bg"])
        self.root.minsize(round(720 * self.scale), round(540 * self.scale))
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        norm_w = min(round(1080 * self.scale), max(720, sw - 80))
        norm_h = min(round(760 * self.scale), max(540, sh - 80))
        x = max(0, (sw - norm_w) // 2)
        y = max(0, (sh - norm_h) // 2 - 16)
        self.root.geometry(f"{norm_w}x{norm_h}+{x}+{y}")

        ico = self.assets / "icon.ico"
        self.logo_photo = None
        if ico.is_file():
            if sys.platform == "win32":
                try:
                    self.root.iconbitmap(str(ico))
                    self.root.wm_iconbitmap(str(ico))
                except Exception:
                    pass
            try:
                img = Image.open(ico).convert("RGBA")
                if sys.platform != "win32":
                    self._icon_photo = ImageTk.PhotoImage(img.resize((32, 32), Image.Resampling.LANCZOS))
                    self.root.iconphoto(True, self._icon_photo)
                logo_px = round(36 * self.scale)
                self.logo_photo = ImageTk.PhotoImage(img.resize((logo_px, logo_px), Image.Resampling.LANCZOS))
            except Exception:
                pass

        self.root.update_idletasks()
        self._apply_dark_titlebar()

        if sys.platform == "win32":
            self.root.state("zoomed")
        else:
            try:
                self.root.attributes("-zoomed", True)
            except tk.TclError:
                self.root.geometry(f"{sw}x{sh}+0+0")

    def _pick_font_family(self) -> str:
        families = {f.lower() for f in tkfont.families(self.root)}
        for cand in ("Montserrat", "Segoe UI", "Ubuntu", "SF Pro Text"):
            if cand.lower() in families:
                return cand
        return "TkDefaultFont"

    def _setup_theme(self) -> None:
        self.font_family = self._pick_font_family()
        base_font = (self.font_family, 10)
        bold_font = (self.font_family, 10, "bold")
        title_font = (self.font_family, 20, "bold")
        sub_font = (self.font_family, 10)

        style = ttk.Style(self.root)
        style.theme_use("clam")

        style.configure(".", background=PALETTE["bg"], foreground=PALETTE["fg"], font=base_font, borderwidth=0)
        style.configure("TFrame", background=PALETTE["bg"])
        style.configure("Card.TFrame", background=PALETTE["card"], relief="flat")
        style.configure("TLabel", background=PALETTE["bg"], foreground=PALETTE["fg"], font=base_font)
        style.configure("Card.TLabel", background=PALETTE["card"], foreground=PALETTE["fg"], font=base_font)
        style.configure("Muted.TLabel", background=PALETTE["bg"], foreground=PALETTE["muted"], font=sub_font)
        style.configure("CardMuted.TLabel", background=PALETTE["card"], foreground=PALETTE["muted"], font=sub_font)
        style.configure("Title.TLabel", background=PALETTE["bg"], foreground=PALETTE["fg"], font=title_font)

        for lvl in ("ok", "warn", "err", "muted", "info"):
            col = PALETTE[lvl]
            style.configure(f"{lvl}.Status.TLabel", background=PALETTE["card"], foreground=col, font=bold_font)
            style.configure(f"{lvl}.Msg.TLabel", background=PALETTE["bg"], foreground=col, font=base_font)

        style.configure(
            "TButton",
            background=PALETTE["surface"],
            foreground=PALETTE["fg"],
            bordercolor=PALETTE["border"],
            lightcolor=PALETTE["surface"],
            darkcolor=PALETTE["surface"],
            focuscolor=PALETTE["border"],
            padding=(12, 8),
            font=bold_font,
        )
        style.map(
            "TButton",
            background=[("disabled", PALETTE["card"]), ("active", PALETTE["surface_hover"]), ("pressed", PALETTE["border"])],
            foreground=[("disabled", PALETTE["muted"]), ("active", PALETTE["fg"])],
        )

        style.configure(
            "Primary.TButton",
            background=PALETTE["accent"],
            foreground="#FFFFFF",
            bordercolor=PALETTE["accent"],
            lightcolor=PALETTE["accent"],
            darkcolor=PALETTE["accent"],
            padding=(14, 8),
            font=bold_font,
        )
        style.map(
            "Primary.TButton",
            background=[("disabled", PALETTE["surface"]), ("active", PALETTE["accent_hover"]), ("pressed", PALETTE["accent"])],
            foreground=[("disabled", PALETTE["muted"]), ("active", "#FFFFFF")],
        )

        style.configure(
            "TEntry",
            fieldbackground=PALETTE["surface"],
            foreground=PALETTE["fg"],
            insertcolor=PALETTE["fg"],
            bordercolor=PALETTE["border"],
            lightcolor=PALETTE["border"],
            darkcolor=PALETTE["border"],
            padding=(8, 6),
        )
        style.map("TEntry", fieldbackground=[("disabled", PALETTE["card"])], foreground=[("disabled", PALETTE["muted"])])

        style.configure("TNotebook", background=PALETTE["bg"], bordercolor=PALETTE["border"], tabmargins=(0, 0, 0, 0))
        style.configure(
            "TNotebook.Tab",
            background=PALETTE["surface"],
            foreground=PALETTE["muted"],
            padding=(16, 9),
            font=bold_font,
            borderwidth=0,
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", PALETTE["card"]), ("active", PALETTE["surface_hover"])],
            foreground=[("selected", PALETTE["fg"]), ("active", PALETTE["fg"])],
        )

        style.configure("TLabelframe", background=PALETTE["card"], bordercolor=PALETTE["border"], relief="solid", borderwidth=1)
        style.configure("TLabelframe.Label", background=PALETTE["card"], foreground=PALETTE["muted"], font=bold_font)

        style.configure("Horizontal.TProgressbar", background=PALETTE["accent_hover"], troughcolor=PALETTE["surface"], thickness=6)
        style.configure(
            "Vertical.TScrollbar",
            background=PALETTE["surface"],
            troughcolor=PALETTE["card"],
            bordercolor=PALETTE["card"],
            arrowcolor=PALETTE["muted"],
        )
        style.map("Vertical.TScrollbar", background=[("active", PALETTE["surface_hover"])])

    def _build_ui(self) -> None:
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(0, weight=1)

        pad = round(20 * self.scale)
        self.body = ttk.Frame(self.root, padding=pad)
        self.body.grid(row=0, column=0, sticky="nsew")
        self.body.columnconfigure(0, weight=1)
        self.body.rowconfigure(4, weight=1)

        header = ttk.Frame(self.body)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        header.columnconfigure(1, weight=1)

        if self.logo_photo is not None:
            ttk.Label(header, image=self.logo_photo).grid(row=0, column=0, rowspan=2, padx=(0, 14), sticky="w")
        ttk.Label(header, text="AGPatcher", style="Title.TLabel").grid(row=0, column=1, sticky="w")
        sub = ttk.Label(
            header,
            text=f"v{__version__} · by FlorichDev · Antigravity App (2.0), IDE, CLI, VS Code Extension",
            style="Muted.TLabel",
        )
        sub.grid(row=1, column=1, sticky="w", pady=(2, 0))
        self._wrap_labels.append(sub)

        self.update_btn = ttk.Button(
            header,
            text=" Проверить обновления",
            image=self.icons.get("update", PALETTE["fg"]),
            compound="left",
            command=self._check_self_update,
        )
        self.update_btn.grid(row=0, column=2, rowspan=2, sticky="e", padx=(12, 0))
        self.controls.append(self.update_btn)

        self.notebook = ttk.Notebook(self.body)
        self.notebook.grid(row=1, column=0, sticky="ew", pady=(0, 12))

        self.paths = {k: tk.StringVar() for k in engine.PRODUCTS}
        self.local_vers = {k: tk.StringVar(value="Версия на ПК: проверка…") for k in engine.PRODUCTS}
        self.google_vers = {k: tk.StringVar(value="Актуально у Google: загрузка…") for k in ("ide", "manager", "cli")}
        self.statuses = {k: tk.StringVar(value="Ожидание проверки") for k in engine.PRODUCTS}
        self.ide_comps = {k: tk.StringVar(value="Ожидание проверки") for k in ("IDE", "agy backend", "bundled installer")}
        self.vscode_comps = {k: tk.StringVar(value="Ожидание проверки") for k in ("extension.js", "agy backend")}

        self._status_widgets: dict[str, ttk.Label] = {}
        self._local_ver_widgets: dict[str, ttk.Label] = {}
        self._google_ver_widgets: dict[str, ttk.Label] = {}
        self._ide_comp_widgets: dict[str, ttk.Label] = {}
        self._vscode_comp_widgets: dict[str, ttk.Label] = {}

        self._build_ide_tab()
        self._build_single_tab("manager", "Папка Antigravity или language_server.exe:")
        self._build_single_tab("cli", "Путь к agy.exe или antigravity.exe:")
        self._build_vscode_tab()

        self.action_bar = ttk.Frame(self.body)
        self.action_bar.grid(row=2, column=0, sticky="ew", pady=(0, 10))
        btn_specs = (
            (" Пропачить всё", "patch", "Primary.TButton", lambda: self.run_action("patch", "all")),
            (" Проверить всё", "check", "TButton", lambda: self.run_action("check", "all")),
            (" Восстановить всё", "restore", "TButton", lambda: self.run_action("restore", "all")),
            (" Применить (вкладка)", "patch", "TButton", lambda: self.run_action("patch", self._current_kind())),
            (" Проверить (вкладка)", "check", "TButton", lambda: self.run_action("check", self._current_kind())),
            (" Восстановить (вкладка)", "restore", "TButton", lambda: self.run_action("restore", self._current_kind())),
        )
        for text, icon_name, style_name, cmd in btn_specs:
            b = ttk.Button(
                self.action_bar,
                text=text,
                image=self.icons.get(icon_name, "#FFFFFF" if style_name == "Primary.TButton" else PALETTE["fg"]),
                compound="left",
                style=style_name,
                command=cmd,
            )
            self._action_buttons.append(b)
            self.controls.append(b)

        status_row = ttk.Frame(self.body)
        status_row.grid(row=3, column=0, sticky="ew", pady=(0, 8))
        status_row.columnconfigure(0, weight=1)
        self.progress = ttk.Progressbar(status_row, mode="indeterminate")
        self.progress.grid(row=0, column=0, sticky="ew")
        self.message = tk.StringVar(value="Поиск установленных компонентов и проверка версий Google…")
        self.msg_label = ttk.Label(status_row, textvariable=self.message, style="muted.Msg.TLabel")
        self.msg_label.grid(row=1, column=0, sticky="w", pady=(6, 0))
        self._wrap_labels.append(self.msg_label)

        log_box = ttk.Frame(self.body, style="Card.TFrame", padding=1)
        log_box.grid(row=4, column=0, sticky="nsew")
        log_box.columnconfigure(0, weight=1)
        log_box.rowconfigure(0, weight=1)
        self.log = tk.Text(
            log_box,
            height=10,
            wrap="word",
            font=("Consolas", 10),
            bg=PALETTE["card"],
            fg=PALETTE["fg"],
            insertbackground=PALETTE["fg"],
            selectbackground=PALETTE["surface_hover"],
            relief="flat",
            padx=12,
            pady=10,
            state="disabled",
        )
        for tag, col in (("ok", PALETTE["ok"]), ("warn", PALETTE["warn"]), ("err", PALETTE["err"]), ("muted", PALETTE["muted"]), ("head", PALETTE["info"])):
            self.log.tag_configure(tag, foreground=col)
        scroll = ttk.Scrollbar(log_box, orient="vertical", command=self.log.yview)
        self.log.configure(yscrollcommand=scroll.set)
        self.log.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")

        footer = ttk.Frame(self.body)
        footer.grid(row=5, column=0, sticky="ew", pady=(10, 0))
        footer.columnconfigure(2, weight=1)
        ttk.Button(
            footer,
            text=" Скопировать лог",
            image=self.icons.get("copy", PALETTE["fg"]),
            compound="left",
            command=self._copy_log,
        ).grid(row=0, column=0, sticky="w")
        ttk.Button(
            footer,
            text=" Открыть CLI",
            image=self.icons.get("cli", PALETTE["fg"]),
            compound="left",
            command=self._open_cli,
        ).grid(row=0, column=1, sticky="w", padx=(8, 0))
        if not fs_ops.is_admin():
            ttk.Button(
                footer,
                text=" Перезапустить от администратора",
                image=self.icons.get("admin", PALETTE["warn"]),
                compound="left",
                command=self._elevate,
            ).grid(row=0, column=3, sticky="e")

        self.body.bind("<Configure>", self._on_resize)
        self._layout_action_bar(self.root.winfo_screenwidth())

    def _on_resize(self, event: tk.Event) -> None:
        if event.widget is not self.body:
            return
        avail = max(320, event.width - round(40 * self.scale))
        for lbl in self._wrap_labels:
            lbl.configure(wraplength=avail)
        self._layout_action_bar(event.width)

    def _layout_action_bar(self, width: int) -> None:
        if width >= round(1120 * self.scale):
            cols = 6
        elif width >= round(780 * self.scale):
            cols = 3
        else:
            cols = 2
        if cols == self._bar_cols:
            return
        self._bar_cols = cols
        for c in range(6):
            self.action_bar.columnconfigure(c, weight=1 if c < cols else 0)
        for idx, btn in enumerate(self._action_buttons):
            r, c = divmod(idx, cols)
            btn.grid(row=r, column=c, sticky="ew", padx=(0 if c == 0 else 6, 0), pady=(0, 6))

    def _path_row(self, parent: ttk.Frame, kind: str, title: str, pick_file: bool) -> None:
        ttk.Label(parent, text=title, style="CardMuted.TLabel").grid(row=0, column=0, columnspan=2, sticky="w")
        entry = ttk.Entry(parent, textvariable=self.paths[kind])
        entry.grid(row=1, column=0, sticky="ew", pady=(4, 10))
        btn = ttk.Button(
            parent,
            text=" Обзор…",
            image=self.icons.get("browse", PALETTE["fg"]),
            compound="left",
            command=lambda: self._browse(kind, pick_file),
        )
        btn.grid(row=1, column=1, sticky="e", padx=(8, 0), pady=(4, 10))
        parent.columnconfigure(0, weight=1)
        self.controls.extend((entry, btn))

    def _version_row(self, parent: ttk.Frame, kind: str, row_idx: int, with_google: bool) -> None:
        box = ttk.Frame(parent, style="Card.TFrame")
        box.grid(row=row_idx, column=0, columnspan=2, sticky="ew", pady=(0, 10))
        box.columnconfigure(0, weight=1)
        lbl_local = ttk.Label(box, textvariable=self.local_vers[kind], style="muted.Status.TLabel")
        lbl_local.grid(row=0, column=0, sticky="w")
        self._local_ver_widgets[kind] = lbl_local
        self._wrap_labels.append(lbl_local)
        if with_google:
            lbl_google = ttk.Label(box, textvariable=self.google_vers[kind], style="muted.Status.TLabel")
            lbl_google.grid(row=1, column=0, sticky="w", pady=(4, 0))
            self._google_ver_widgets[kind] = lbl_google
            self._wrap_labels.append(lbl_google)

    def _build_ide_tab(self) -> None:
        tab = ttk.Frame(self.notebook, style="Card.TFrame", padding=16)
        self.notebook.add(tab, text=f"  {TITLES['ide']}  ")
        self._path_row(tab, "ide", "Папка Antigravity IDE или main.js:", False)
        self._version_row(tab, "ide", 2, True)
        box = ttk.LabelFrame(tab, text="Компоненты", padding=10)
        box.grid(row=3, column=0, columnspan=2, sticky="ew")
        box.columnconfigure(1, weight=1)
        for idx, (key, label) in enumerate((
            ("IDE", "Вход в IDE (main.js)"),
            ("agy backend", "Встроенный агент (agy.exe)"),
            ("bundled installer", "Загрузчик расширения"),
        )):
            ttk.Label(box, text=label, style="Card.TLabel").grid(row=idx, column=0, sticky="w", padx=(0, 18), pady=3)
            st_lbl = ttk.Label(box, textvariable=self.ide_comps[key], style="muted.Status.TLabel")
            st_lbl.grid(row=idx, column=1, sticky="w", pady=3)
            self._ide_comp_widgets[key] = st_lbl

    def _build_single_tab(self, kind: str, label: str) -> None:
        tab = ttk.Frame(self.notebook, style="Card.TFrame", padding=16)
        self.notebook.add(tab, text=f"  {TITLES[kind]}  ")
        self._path_row(tab, kind, label, True)
        self._version_row(tab, kind, 2, True)
        line = ttk.Frame(tab, style="Card.TFrame")
        line.grid(row=3, column=0, columnspan=2, sticky="ew", pady=4)
        ttk.Label(line, text="Статус:", style="Card.TLabel").pack(side="left", padx=(0, 12))
        st_lbl = ttk.Label(line, textvariable=self.statuses[kind], style="muted.Status.TLabel")
        st_lbl.pack(side="left")
        self._status_widgets[kind] = st_lbl

    def _build_vscode_tab(self) -> None:
        tab = ttk.Frame(self.notebook, style="Card.TFrame", padding=16)
        self.notebook.add(tab, text=f"  {TITLES['vscode']}  ")
        self._path_row(tab, "vscode", "Путь к extension.js:", True)
        box = ttk.LabelFrame(tab, text="Компоненты", padding=10)
        box.grid(row=2, column=0, columnspan=2, sticky="ew")
        box.columnconfigure(1, weight=1)
        for idx, (key, label) in enumerate((("extension.js", "Загрузчик (extension.js)"), ("agy backend", "Бинарь agy.exe"))):
            ttk.Label(box, text=label, style="Card.TLabel").grid(row=idx, column=0, sticky="w", padx=(0, 18), pady=3)
            st_lbl = ttk.Label(box, textvariable=self.vscode_comps[key], style="muted.Status.TLabel")
            st_lbl.grid(row=idx, column=1, sticky="w", pady=3)
            self._vscode_comp_widgets[key] = st_lbl

    def _set_badge(self, lbl: ttk.Label, level: str) -> None:
        icon = self.icons.get(level, PALETTE[level], size=13)
        lbl.configure(style=f"{level}.Status.TLabel", image=icon or "", compound="left")

    def _current_kind(self) -> str:
        return engine.PRODUCTS[self.notebook.index(self.notebook.select())]

    def _browse(self, kind: str, pick_file: bool) -> None:
        chosen = filedialog.askopenfilename(parent=self.root, title=TITLES[kind]) if pick_file else filedialog.askdirectory(parent=self.root, title=TITLES[kind])
        if chosen:
            self.paths[kind].set(chosen)
            self.run_action("check", kind)

    def _classify_log_line(self, line: str) -> str:
        low = line.lower()
        if "[!]" in line or "ошибка" in low or "error" in low or "не найден" in low or "unsupported" in low:
            return "err"
        if "[+]" in line or "patched" in low or "актуальн" in low or "успеш" in low:
            return "ok"
        if "предупреж" in low or "устарел" in low or "outdated" in low or "partial" in low:
            return "warn"
        if line.startswith("---"):
            return "head"
        return "muted"

    def _append_log(self, text: str, tag: str | None = None) -> None:
        self.log_text += text
        self.log.configure(state="normal")
        for line in text.splitlines(keepends=True):
            t = tag or self._classify_log_line(line)
            self.log.insert("end", line, t)
        self.log.see("end")
        self.log.configure(state="disabled")

    def _startup_checks(self) -> None:
        self.run_action("check", "all")
        threading.Thread(target=self._fetch_google_worker, daemon=True).start()

    def _fetch_google_worker(self) -> None:
        try:
            gvers = versions.fetch_google_versions(timeout=10.0)
            self.events.put(("google_versions", gvers))
        except Exception as exc:
            self.events.put(("google_error", str(exc)))

    def run_action(self, action: str, scope: str) -> None:
        if self.busy:
            return
        self.busy = True
        for w in self.controls:
            w.configure(state="disabled")
        self.progress.start(12)
        self.msg_label.configure(style="info.Msg.TLabel")
        self.message.set({"check": "Проверка компонентов…", "patch": "Применение патча…", "restore": "Восстановление из .bak…"}[action])
        raw_paths = {k: self.paths[k].get() for k in engine.PRODUCTS}
        self._append_log(f"\n--- {action} ({scope}) ---\n", "head")
        threading.Thread(target=self._worker, args=(action, scope, raw_paths), daemon=True).start()

    def _worker(self, action: str, scope: str, raw_paths: dict[str, str]) -> None:
        stream = _LogStream(self.events)
        targets = engine.PRODUCTS if scope == "all" else (scope,)
        results: dict[str, engine.TargetStatus] = {}
        errors: list[str] = []
        fn = {"check": engine.inspect_target, "patch": engine.patch_target, "restore": engine.restore_target}[action]
        with contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
            if action == "check" and scope == "all":
                results = engine.inspect_all_parallel(raw_paths)
                for k, res in results.items():
                    if res.path:
                        self.events.put(("path", (k, str(res.path))))
            else:
                for kind in targets:
                    p_val = raw_paths[kind]
                    if scope == "all" and action in ("patch", "restore") and not p_val:
                        results[kind] = engine.TargetStatus(kind, None, "missing")
                        continue
                    try:
                        res = fn(kind, p_val)
                        results[kind] = res
                        if res.path:
                            self.events.put(("path", (kind, str(res.path))))
                    except Exception as exc:
                        res = engine.inspect_target(kind, p_val)
                        res.error = str(exc)
                        results[kind] = res
                        errors.append(f"{TITLES[kind]}: {exc}")
                        stream.write(f"[!] {TITLES[kind]}: {exc}\n")
        self.events.put(("done", (action, results, errors)))

    def _poll(self) -> None:
        try:
            while True:
                ev, data = self.events.get_nowait()
                if ev == "log":
                    self._append_log(data)
                elif ev == "path":
                    k, v = data
                    self.paths[k].set(v)
                elif ev == "google_versions":
                    self.google_versions = data
                    self._refresh_version_badges()
                    parts = [f"{TITLES[k]} v{v}" for k, v in data.items() if k in TITLES]
                    self._append_log(f"[+] Актуальные версии Google: {', '.join(parts)}\n", "ok")
                elif ev == "google_error":
                    for k in self.google_vers:
                        self.google_vers[k].set("Актуально у Google: недоступно (офлайн)")
                        self._set_badge(self._google_ver_widgets[k], "warn")
                    self._append_log(f"[!] Не удалось получить версии Google: {data}\n", "warn")
                elif ev == "update_result":
                    self._handle_update_result(*data)
                elif ev == "update_done":
                    self._handle_update_downloaded(*data)
                elif ev == "done":
                    self._finish(*data)
        except queue.Empty:
            pass
        self.root.after(50, self._poll)

    def _refresh_version_badges(self) -> None:
        for kind in ("ide", "manager", "cli"):
            res = self.last_results.get(kind)
            local_ver = res.version if res else None
            remote_ver = self.google_versions.get(kind)

            if res is None:
                continue
            if res.status == "missing":
                self.local_vers[kind].set("На ПК: не установлено")
                self._set_badge(self._local_ver_widgets[kind], "err")
            elif local_ver:
                self.local_vers[kind].set(f" На ПК: v{local_ver}")
                cmp_res = versions.compare_versions(local_ver, remote_ver)
                lvl = "ok" if cmp_res in ("latest", "ahead") else "warn" if cmp_res == "outdated" else "info"
                self._set_badge(self._local_ver_widgets[kind], lvl)
            else:
                self.local_vers[kind].set(" На ПК: установлено (версия не определена)")
                self._set_badge(self._local_ver_widgets[kind], "warn")

            if remote_ver:
                cmp_res = versions.compare_versions(local_ver, remote_ver)
                if res.status == "missing":
                    self.google_vers[kind].set(f" Актуально у Google: v{remote_ver}")
                    self._set_badge(self._google_ver_widgets[kind], "muted")
                elif cmp_res == "outdated":
                    self.google_vers[kind].set(f" Актуально у Google: v{remote_ver} (требуется обновление)")
                    self._set_badge(self._google_ver_widgets[kind], "warn")
                elif cmp_res in ("latest", "ahead"):
                    self.google_vers[kind].set(f" Актуально у Google: v{remote_ver} (актуальная версия)")
                    self._set_badge(self._google_ver_widgets[kind], "ok")
                else:
                    self.google_vers[kind].set(f" Актуально у Google: v{remote_ver}")
                    self._set_badge(self._google_ver_widgets[kind], "muted")

    def _finish(self, action: str, results: dict[str, engine.TargetStatus], errors: list[str]) -> None:
        self.busy = False
        self.progress.stop()
        for w in self.controls:
            w.configure(state="normal")

        self.last_results.update(results)
        for kind, res in results.items():
            if kind == "ide":
                for k, var in self.ide_comps.items():
                    st = res.components.get(k)
                    txt = STATE_TEXT.get(st, "Отсутствует" if res.path else "Не найдено")
                    lvl = STATE_LEVEL.get(st, "err")
                    var.set(f" {txt}")
                    self._set_badge(self._ide_comp_widgets[k], lvl)
            elif kind == "vscode":
                for k, var in self.vscode_comps.items():
                    st = res.components.get(k)
                    txt = STATE_TEXT.get(st, STATE_TEXT.get(res.status, "Не найдено"))
                    lvl = STATE_LEVEL.get(st or res.status, "err")
                    var.set(f" {txt}")
                    self._set_badge(self._vscode_comp_widgets[k], lvl)
            else:
                txt = STATE_TEXT.get(res.status, res.status)
                lvl = STATE_LEVEL.get(res.status, "err")
                self.statuses[kind].set(f" {txt}")
                self._set_badge(self._status_widgets[kind], lvl)

        self._refresh_version_badges()

        summary = {k: {**asdict(v), "path": str(v.path) if v.path else None} for k, v in results.items()}
        for k, item in summary.items():
            st = item["status"]
            tag = STATE_LEVEL.get(st, "muted")
            ver_part = f" v{item['version']}" if item.get("version") else ""
            self._append_log(f"  {TITLES[k]}{ver_part}: {STATE_TEXT.get(st, st)}\n", tag)

        if errors:
            self.msg_label.configure(style="err.Msg.TLabel")
            self.message.set(errors[0])
        elif action == "patch":
            self.msg_label.configure(style="ok.Msg.TLabel")
            self.message.set("Патч применён к найденным компонентам.")
        elif action == "restore":
            self.msg_label.configure(style="ok.Msg.TLabel")
            self.message.set("Восстановление завершено.")
        else:
            found = [TITLES[k] for k, v in results.items() if v.status != "missing"]
            if found:
                self.msg_label.configure(style="ok.Msg.TLabel")
                self.message.set(f"Найдено: {', '.join(found)}")
            else:
                self.msg_label.configure(style="err.Msg.TLabel")
                self.message.set("Установки Antigravity не найдены.")

    def _check_self_update(self) -> None:
        if self.updating or self.busy:
            return
        self.updating = True
        self.update_btn.configure(state="disabled")
        self.progress.start(12)
        self.msg_label.configure(style="info.Msg.TLabel")
        self.message.set("Проверка обновлений AGPatcher на GitHub Releases…")
        threading.Thread(target=self._update_check_worker, daemon=True).start()

    def _update_check_worker(self) -> None:
        try:
            has_upd, info = versions.check_app_update(timeout=10.0)
            self.events.put(("update_result", (has_upd, info, None)))
        except Exception as exc:
            self.events.put(("update_result", (False, None, str(exc))))

    def _handle_update_result(self, has_upd: bool, info: versions.ReleaseInfo | None, err: str | None) -> None:
        self.updating = False
        self.progress.stop()
        self.update_btn.configure(state="normal")
        if err:
            self.msg_label.configure(style="warn.Msg.TLabel")
            self.message.set(f"Не удалось проверить обновления: {err}")
            self._append_log(f"[!] Проверка обновлений: {err}\n", "warn")
            return
        assert info is not None
        if not has_upd:
            self.msg_label.configure(style="ok.Msg.TLabel")
            self.message.set(f"Установлена актуальная версия AGPatcher v{__version__}.")
            self._append_log(f"[+] AGPatcher v{__version__} актуален (GitHub: {info.tag}).\n", "ok")
            return

        sha_line = f"\nSHA256: {info.sha256[:16]}…" if info.sha256 else "\nSHA256 в релизе не указан."
        if not getattr(sys, "frozen", False) or not info.asset_url:
            if messagebox.askyesno(
                "Доступно обновление",
                f"Вышла новая версия AGPatcher {info.tag} (текущая v{__version__}).{sha_line}\n\nОткрыть страницу релиза на GitHub?",
                parent=self.root,
            ) and info.html_url:
                webbrowser.open(info.html_url)
            return

        if messagebox.askyesno(
            "Доступно обновление",
            f"Вышла новая версия AGPatcher {info.tag} (текущая v{__version__}).{sha_line}\n\nСкачать и установить автоматически?",
            parent=self.root,
        ):
            self.updating = True
            self.update_btn.configure(state="disabled")
            self.progress.start(12)
            self.msg_label.configure(style="info.Msg.TLabel")
            self.message.set(f"Загрузка обновления {info.tag}…")
            threading.Thread(target=self._download_update_worker, args=(info,), daemon=True).start()

    def _download_update_worker(self, info: versions.ReleaseInfo) -> None:
        try:
            exe_path = versions.download_and_verify_asset(info, timeout=60.0)
            self.events.put(("update_done", (exe_path, None)))
        except Exception as exc:
            self.events.put(("update_done", (None, str(exc))))

    def _handle_update_downloaded(self, exe_path: Path | None, err: str | None) -> None:
        self.updating = False
        self.progress.stop()
        self.update_btn.configure(state="normal")
        if err or not exe_path:
            self.msg_label.configure(style="err.Msg.TLabel")
            self.message.set(f"Ошибка загрузки обновления: {err}")
            self._append_log(f"[!] Ошибка обновления: {err}\n", "err")
            return
        try:
            versions.launch_self_replace(exe_path)
            self.root.destroy()
        except Exception as exc:
            self.msg_label.configure(style="err.Msg.TLabel")
            self.message.set(f"Не удалось запустить обновление: {exc}")
            self._append_log(f"[!] Ошибка перезапуска: {exc}\n", "err")

    def _copy_log(self) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(self.log_text)
        self.msg_label.configure(style="info.Msg.TLabel")
        self.message.set("Лог скопирован в буфер обмена.")

    def _open_cli(self) -> None:
        if getattr(sys, "frozen", False):
            subprocess.Popen([sys.executable, "--cli"], creationflags=subprocess.CREATE_NEW_CONSOLE)
        else:
            subprocess.Popen([sys.executable, "-m", "ag_patcher", "--cli"], creationflags=subprocess.CREATE_NEW_CONSOLE)

    def _elevate(self) -> None:
        if os.name != "nt":
            return
        exe = sys.executable
        args = [] if getattr(sys, "frozen", False) else ["-m", "ag_patcher"]
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, subprocess.list2cmdline(args), None, 1)
        if rc > 32:
            self.root.destroy()

    def _on_close(self) -> None:
        if self.busy or self.updating:
            messagebox.showinfo("Операция выполняется", "Дождитесь завершения текущей операции.", parent=self.root)
            return
        self.root.destroy()


def run_gui() -> int:
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("FlorichDev.AGPatcher")
        except Exception:
            pass
        try:
            ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass
    _load_private_fonts(_assets_dir())
    root = tk.Tk()
    AppWindow(root)
    root.mainloop()
    return 0
