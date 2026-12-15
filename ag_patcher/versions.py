from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

from ag_patcher import __version__

CHANGELOG_URL = "https://antigravity.google/docs/changelog/"
DEFAULT_GITHUB_REPO = os.environ.get("AGPATCHER_GITHUB_REPO", "florichdev/AGPatcher")

_REL_ANCHOR_RE = re.compile(r'href="#rel-(hub|cli|ide)-(\d+(?:\.\d+)+)"')
_SHA256_RE = re.compile(r"\b([0-9a-fA-F]{64})\b")


@dataclass(frozen=True)
class ReleaseInfo:
    version: str
    tag: str
    html_url: str
    asset_url: str | None
    asset_name: str | None
    sha256: str | None
    sha256_url: str | None
    notes: str = ""


def parse_version(ver: str | None) -> tuple[int, ...]:
    if not ver:
        return ()
    cleaned = ver.strip().lstrip("vV")
    parts = re.findall(r"\d+", cleaned)
    return tuple(int(p) for p in parts)


def compare_versions(local_ver: str | None, remote_ver: str | None) -> str:
    lv = parse_version(local_ver)
    rv = parse_version(remote_ver)
    if not lv or not rv:
        return "unknown"
    width = max(len(lv), len(rv))
    lv += (0,) * (width - len(lv))
    rv += (0,) * (width - len(rv))
    if lv < rv:
        return "outdated"
    if lv > rv:
        return "ahead"
    return "latest"


def _http_get(url: str, timeout: float = 10.0, accept: str | None = None) -> bytes:
    headers = {"User-Agent": f"AGPatcher/{__version__}"}
    if accept:
        headers["Accept"] = accept
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def parse_google_changelog(html: str) -> dict[str, str]:
    buckets: dict[str, list[str]] = {"manager": [], "cli": [], "ide": []}
    key_map = {"hub": "manager", "cli": "cli", "ide": "ide"}
    for kind, ver in _REL_ANCHOR_RE.findall(html):
        buckets[key_map[kind]].append(ver)
    result: dict[str, str] = {}
    for k, vers in buckets.items():
        if vers:
            result[k] = max(vers, key=parse_version)
    return result


def fetch_google_versions(timeout: float = 10.0) -> dict[str, str]:
    html = _http_get(CHANGELOG_URL, timeout=timeout).decode("utf-8", errors="replace")
    return parse_google_changelog(html)


def _extract_sha256_from_text(text: str, asset_name: str | None = None) -> str | None:
    if asset_name:
        for line in text.splitlines():
            if asset_name in line:
                m = _SHA256_RE.search(line)
                if m:
                    return m.group(1).lower()
    m = _SHA256_RE.search(text)
    return m.group(1).lower() if m else None


def parse_github_release(payload: dict) -> ReleaseInfo:
    tag = str(payload.get("tag_name") or "").strip()
    ver = tag.lstrip("vV")
    html_url = str(payload.get("html_url") or "")
    body = str(payload.get("body") or "")
    assets = payload.get("assets") or []

    exe_asset = None
    sha_asset = None
    for a in assets:
        name = str(a.get("name") or "")
        low = name.lower()
        if low.endswith(".exe") and (exe_asset is None or "agpatcher" in low):
            exe_asset = a
        elif low.endswith(".sha256") or "sha256" in low:
            sha_asset = a

    asset_name = str(exe_asset["name"]) if exe_asset else None
    asset_url = str(exe_asset["browser_download_url"]) if exe_asset else None
    sha_url = str(sha_asset["browser_download_url"]) if sha_asset else None

    sha256 = None
    if exe_asset and isinstance(exe_asset.get("digest"), str):
        digest = exe_asset["digest"]
        if digest.lower().startswith("sha256:"):
            digest = digest.split(":", 1)[1]
        if _SHA256_RE.fullmatch(digest.strip()):
            sha256 = digest.strip().lower()
    if not sha256 and body:
        sha256 = _extract_sha256_from_text(body, asset_name)

    return ReleaseInfo(
        version=ver,
        tag=tag,
        html_url=html_url,
        asset_url=asset_url,
        asset_name=asset_name,
        sha256=sha256,
        sha256_url=sha_url,
        notes=body,
    )


def check_app_update(repo: str = DEFAULT_GITHUB_REPO, timeout: float = 10.0) -> tuple[bool, ReleaseInfo]:
    url = f"https://api.github.com/repos/{repo}/releases/latest"
    raw = _http_get(url, timeout=timeout, accept="application/vnd.github+json")
    info = parse_github_release(json.loads(raw.decode("utf-8")))
    if not info.sha256 and info.sha256_url:
        try:
            sha_text = _http_get(info.sha256_url, timeout=timeout).decode("utf-8", errors="replace")
            resolved = _extract_sha256_from_text(sha_text, info.asset_name)
            if resolved:
                info = ReleaseInfo(
                    version=info.version,
                    tag=info.tag,
                    html_url=info.html_url,
                    asset_url=info.asset_url,
                    asset_name=info.asset_name,
                    sha256=resolved,
                    sha256_url=info.sha256_url,
                    notes=info.notes,
                )
        except Exception:
            pass
    has_update = compare_versions(__version__, info.version) == "outdated"
    return has_update, info


def download_and_verify_asset(info: ReleaseInfo, timeout: float = 60.0) -> Path:
    if not info.asset_url:
        raise RuntimeError("В релизе не найден .exe файл для загрузки")
    fd, tmp_name = tempfile.mkstemp(prefix="AGPatcher_update_", suffix=".exe")
    os.close(fd)
    dest = Path(tmp_name)
    hasher = hashlib.sha256()
    try:
        req = urllib.request.Request(info.asset_url, headers={"User-Agent": f"AGPatcher/{__version__}"})
        with urllib.request.urlopen(req, timeout=timeout) as resp, open(dest, "wb") as out:
            while chunk := resp.read(65536):
                out.write(chunk)
                hasher.update(chunk)
        if info.sha256:
            actual = hasher.hexdigest().lower()
            if actual != info.sha256.lower():
                raise ValueError(f"Контрольная сумма SHA256 не совпала ({actual} != {info.sha256})")
        return dest
    except Exception:
        dest.unlink(missing_ok=True)
        raise


def launch_self_replace(new_exe: Path) -> None:
    if os.name != "nt" or not getattr(sys, "frozen", False):
        raise RuntimeError("Автозамена доступна только для собранного Windows .exe")
    target = Path(sys.executable).resolve()
    pid = os.getpid()
    fd, bat_name = tempfile.mkstemp(prefix="agpatcher_updater_", suffix=".bat")
    os.close(fd)
    bat = Path(bat_name)
    script = (
        "@echo off\r\n"
        f":wait\r\n"
        f'tasklist /FI "PID eq {pid}" 2>NUL | find "{pid}" >NUL\r\n'
        "if not errorlevel 1 (\r\n"
        "  ping -n 2 127.0.0.1 >NUL\r\n"
        "  goto wait\r\n"
        ")\r\n"
        f'move /Y "{new_exe}" "{target}" >NUL\r\n'
        f'start "" "{target}"\r\n'
        f'del "%~f0"\r\n'
    )
    bat.write_text(script, encoding="utf-8")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.Popen(["cmd", "/c", str(bat)], creationflags=flags)
