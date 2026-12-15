from concurrent.futures import ThreadPoolExecutor
import glob
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys


def clean_input_path(raw: str) -> str:
    return raw.strip().strip('"').strip("'")


def _dedup_newest(paths: list[str | Path]) -> list[Path]:
    seen: set[str] = set()
    existing = [Path(p) for p in paths if p and os.path.exists(p)]
    existing.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    out: list[Path] = []
    for p in existing:
        key = os.path.normcase(os.path.realpath(p))
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


def _win_roots() -> list[Path]:
    roots: list[str] = []
    for var in ("LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "ProgramData", "APPDATA"):
        val = os.environ.get(var)
        if val:
            roots.extend((val, os.path.join(val, "Programs")))
    for var in ("USERPROFILE", "SCOOP"):
        val = os.environ.get(var)
        if val:
            roots.append(os.path.join(val, "scoop", "apps") if var == "USERPROFILE" else os.path.join(val, "apps"))
    try:
        import winreg
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            for subkey in (
                r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
                r"SOFTWARE\Wow6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
            ):
                try:
                    with winreg.OpenKey(hive, subkey) as key:
                        for i in range(winreg.QueryInfoKey(key)[0]):
                            try:
                                name = winreg.EnumKey(key, i)
                                with winreg.OpenKey(key, name) as sub:
                                    disp, _ = winreg.QueryValueEx(sub, "DisplayName")
                                    if disp and "antigravity" in disp.lower():
                                        loc, _ = winreg.QueryValueEx(sub, "InstallLocation")
                                        if loc:
                                            roots.append(loc)
                            except OSError:
                                pass
                except OSError:
                    pass
    except ImportError:
        pass
    return [Path(r) for r in roots if os.path.isdir(r)]


def _posix_roots() -> list[Path]:
    home = Path.home()
    roots = ["/opt", "/usr/share", "/usr/lib", "/usr/local/share", "/usr/local/lib", str(home / ".local" / "share")]
    if sys.platform == "darwin":
        roots.extend(("/Applications", str(home / "Applications")))
    return [Path(r) for r in roots if os.path.isdir(r)]


def find_ide_main_js() -> Path | None:
    rel = os.path.join("resources", "app", "out", "main.js")
    cands: list[str] = []
    if os.name == "nt":
        for root in _win_roots():
            cands.append(str(root / rel))
            cands.extend(glob.glob(str(root / "*ntigravity*IDE*" / rel)))
            cands.extend(glob.glob(str(root / "antigravity-ide" / "*" / rel)))
    else:
        for root in _posix_roots():
            cands.append(str(root / rel))
            cands.extend(glob.glob(str(root / "*ntigravity*" / rel)))
            if sys.platform == "darwin":
                cands.extend(glob.glob(str(root / "*ntigravity*.app" / "Contents" / "Resources" / "app" / "out" / "main.js")))
    hits = _dedup_newest(cands)
    return hits[0] if hits else None


def resolve_ide_main_js(raw: str) -> Path | None:
    p = Path(clean_input_path(raw))
    if not p.exists():
        return None
    if p.is_file():
        return p if p.name == "main.js" else None
    for sub in (
        Path("resources") / "app" / "out" / "main.js",
        Path("out") / "main.js",
        Path("Contents") / "Resources" / "app" / "out" / "main.js",
    ):
        cand = p / sub
        if cand.is_file():
            return cand
    return None


def read_ide_version(main_js: Path) -> str | None:
    app_dir = main_js.parent.parent
    for fname, keys in (("product.json", ("ideVersion", "version")), ("package.json", ("version",))):
        jf = app_dir / fname
        if jf.is_file():
            try:
                data = json.loads(jf.read_text(encoding="utf-8"))
                for k in keys:
                    if data.get(k):
                        return str(data[k])
            except Exception:
                pass
    return None


def find_manager_binary() -> Path | None:
    exe = "language_server.exe" if os.name == "nt" else "language_server"
    rel = os.path.join("resources", "bin", exe)
    cands: list[str] = []
    if w := shutil.which("language_server"):
        cands.append(w)
    if os.name == "nt":
        for root in _win_roots():
            cands.append(str(root / rel))
            cands.extend(glob.glob(str(root / "*ntigravity*" / rel)))
    else:
        for root in _posix_roots():
            cands.append(str(root / rel))
            cands.extend(glob.glob(str(root / "*ntigravity*" / rel)))
            if sys.platform == "darwin":
                for res in ("Resources", "resources"):
                    cands.extend(glob.glob(str(root / "*ntigravity*.app" / "Contents" / res / "bin" / "language_server")))
    hits = _dedup_newest(cands)
    return hits[0] if hits else None


def resolve_manager_binary(raw: str) -> Path | None:
    p = Path(clean_input_path(raw))
    if not p.exists():
        return None
    exe = "language_server.exe" if os.name == "nt" else "language_server"
    if p.is_file():
        return p if p.name in ("language_server", "language_server.exe") else None
    for sub in (
        Path("resources") / "bin" / exe,
        Path(exe),
        Path("Contents") / "Resources" / "bin" / "language_server",
        Path("Contents") / "resources" / "bin" / "language_server",
    ):
        cand = p / sub
        if cand.is_file():
            return cand
    return None


def read_manager_version(mgr_bin: Path) -> str | None:
    res_dir = mgr_bin.parent.parent
    asar = res_dir / "app.asar"
    if not asar.is_file():
        return None
    try:
        with open(asar, "rb") as f:
            hdr = f.read(16)
            if len(hdr) < 16:
                return None
            data_offset = 8 + struct.unpack_from("<I", hdr, 4)[0]
            json_size = struct.unpack_from("<I", hdr, 12)[0]
            if json_size > 10 * 1024 * 1024:
                return None
            meta = json.loads(f.read(json_size).decode("utf-8", errors="replace"))
            pkg = meta.get("files", {}).get("package.json")
            if not pkg:
                return None
            f.seek(data_offset + int(pkg["offset"]))
            pkg_data = json.loads(f.read(int(pkg["size"])).decode("utf-8", errors="replace"))
            return pkg_data.get("version")
    except Exception:
        return None


def find_cli_binary() -> Path | None:
    cands: list[str] = []
    for name in ("agy", "antigravity"):
        if w := shutil.which(name):
            cands.append(w)
    if os.name == "nt":
        for root in _win_roots():
            cands.extend(glob.glob(str(root / "agy" / "bin" / "agy.exe")))
            cands.extend(glob.glob(str(root / "agy" / "*" / "bin" / "agy.exe")))
            cands.extend(glob.glob(str(root / "agy*" / "agy.exe")))
    else:
        for d in ("/usr/local/bin", "/usr/bin", "/opt/antigravity/bin", str(Path.home() / ".local" / "bin")):
            for n in ("agy", "antigravity"):
                cands.append(os.path.join(d, n))
    hits = _dedup_newest(cands)
    return hits[0] if hits else None


def resolve_cli_binary(raw: str) -> Path | None:
    p = Path(clean_input_path(raw))
    if not p.exists():
        return None
    if p.is_file():
        return p
    for name in ("agy.exe", "antigravity.exe", "agy", "antigravity"):
        for sub in (Path(name), Path("bin") / name):
            cand = p / sub
            if cand.is_file():
                return cand
    return None


def find_vscode_extension_js() -> Path | None:
    home = Path.home()
    roots = [home / ".vscode" / "extensions", home / ".vscode-insiders" / "extensions", home / ".cursor" / "extensions"]
    cands: list[str] = []
    for r in roots:
        if r.is_dir():
            cands.extend(glob.glob(str(r / "*antigravity*" / "vscode" / "extension.js")))
            cands.extend(glob.glob(str(r / "*agy*" / "vscode" / "extension.js")))
    hits = _dedup_newest(cands)
    return hits[0] if hits else None


def resolve_vscode_extension_js(raw: str) -> Path | None:
    p = Path(clean_input_path(raw))
    if not p.exists():
        return None
    if p.is_file():
        return p if p.name == "extension.js" else None
    for sub in (Path("vscode") / "extension.js", Path("extension.js")):
        cand = p / sub
        if cand.is_file():
            return cand
    return None


def find_gemini_agy_binary() -> Path | None:
    exe = "agy.exe" if os.name == "nt" else "agy"
    cand = Path.home() / ".gemini" / "bin" / exe
    return cand if cand.is_file() else None


def read_cli_version(cli_bin: Path) -> str | None:
    if not cli_bin.is_file():
        return None
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        res = subprocess.run(
            [str(cli_bin), "--version"],
            capture_output=True,
            text=True,
            timeout=3,
            creationflags=flags,
        )
        m = re.search(r"\b(\d+\.\d+\.\d+)\b", res.stdout or res.stderr or "")
        return m.group(1) if m else None
    except Exception:
        return None


def discover_all() -> dict[str, Path | None]:
    finders = {
        "ide": find_ide_main_js,
        "manager": find_manager_binary,
        "cli": find_cli_binary,
        "vscode": find_vscode_extension_js,
    }
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = {k: pool.submit(fn) for k, fn in finders.items()}
        return {k: fut.result() for k, fut in futs.items()}
