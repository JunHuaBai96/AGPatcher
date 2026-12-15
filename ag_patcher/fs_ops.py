import ctypes
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time


def atomic_write(path: Path, data: bytes) -> None:
    path = Path(path)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        if path.exists():
            shutil.copystat(path, tmp)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def is_file_locked(path: Path) -> bool:
    if os.name != "nt" or not path.exists():
        return False
    try:
        with open(path, "r+b"):
            return False
    except PermissionError:
        return True
    except OSError:
        return False


def running_processes_under(root_dir: Path) -> list[str]:
    if os.name != "nt":
        return []
    root_norm = os.path.normcase(str(root_dir.resolve()))
    ps = (
        f"$r = {root_norm!r}; "
        "Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath } | "
        "ForEach-Object { $_.Name + '|' + $_.ExecutablePath }"
    )
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except Exception:
        return []
    found = []
    for line in res.stdout.splitlines():
        if "|" not in line:
            continue
        name, exe = line.split("|", 1)
        if os.path.normcase(exe.strip()).startswith(root_norm + os.sep):
            found.append(name.strip())
    return found


def backup_file(path: Path, suffix: str = ".bak", archive_changed: bool = True) -> Path:
    bak = Path(str(path) + suffix)
    raw = path.read_bytes()
    if bak.exists():
        if bak.read_bytes() == raw:
            return bak
        if archive_changed:
            arch = Path(f"{bak}.{time.strftime('%Y%m%d-%H%M%S')}")
            if arch.exists():
                arch = Path(f"{bak}.{time.time_ns()}")
            shutil.copy2(bak, arch)
    shutil.copy2(path, bak)
    return bak


def restore_backup(path: Path, suffix: str = ".bak") -> bool:
    bak = Path(str(path) + suffix)
    if not bak.is_file():
        return False
    atomic_write(path, bak.read_bytes())
    return True


def post_binary_fix(path: Path) -> None:
    if os.name != "nt":
        try:
            os.chmod(path, os.stat(path).st_mode | 0o755)
        except OSError:
            pass
    if sys.platform == "darwin":
        subprocess.run(["xattr", "-d", "com.apple.quarantine", str(path)], capture_output=True)
        subprocess.run(["codesign", "--force", "--sign", "-", str(path)], capture_output=True)


def clear_ide_cache() -> None:
    home = Path.home()
    if os.name == "nt":
        bases = [
            Path(os.path.expandvars(r"%APPDATA%\Antigravity IDE")),
            Path(os.path.expandvars(r"%USERPROFILE%\scoop\persist\antigravity-ide\data\user-data")),
        ]
    elif sys.platform == "darwin":
        bases = [home / "Library" / "Application Support" / "Antigravity IDE"]
    else:
        cfg = Path(os.environ.get("XDG_CONFIG_HOME") or (home / ".config"))
        bases = [cfg / "Antigravity IDE"]
    for base in bases:
        for sub in ("CachedData", os.path.join("Code Cache", "js")):
            shutil.rmtree(base / sub, ignore_errors=True)


def is_admin() -> bool:
    if os.name != "nt":
        return os.geteuid() == 0
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False
