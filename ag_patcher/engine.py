from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import mmap
from pathlib import Path
from typing import Callable

from ag_patcher import fs_ops, locate, rules

PRODUCTS = ("ide", "manager", "cli", "vscode")
ScanHits = list[tuple[str, list[int], rules.BinaryRule]]
ScanFn = Callable[[rules.ByteBuffer], tuple[str, ScanHits]]


@dataclass
class TargetStatus:
    kind: str
    path: Path | None
    status: str
    version: str | None = None
    components: dict[str, str] = field(default_factory=dict)
    details: list[str] = field(default_factory=list)
    error: str | None = None


def _scan_rules(data: rules.ByteBuffer, rule_group: tuple[rules.BinaryRule, ...], require_all: bool = False) -> tuple[str, ScanHits]:
    hits: ScanHits = []
    last_err: Exception | None = None
    for r in rule_group:
        try:
            st, offs = r.scan(data)
            hits.append((st, offs, r))
        except LookupError as exc:
            last_err = exc
            if require_all:
                raise
    if not hits:
        raise last_err or LookupError("no matching gate signature")
    states = {st for st, _, _ in hits}
    if states == {"patched"}:
        return "patched", hits
    status = "unpatched" if states == {"unpatched"} else "partial"
    return status, hits


def _apply_hits(data: bytes, status: str, hits: ScanHits) -> tuple[bytes, str, list[str]]:
    if status == "patched":
        return data, "patched", [r.name for _, _, r in hits]
    buf = bytearray(data)
    applied: list[str] = []
    for st, offs, r in hits:
        if st == "unpatched":
            for off in offs:
                buf[off : off + len(r.fix)] = r.fix
            applied.append(f"{r.name} ({len(offs)}x)")
    return bytes(buf), status, applied


def scan_manager(data: rules.ByteBuffer) -> tuple[str, ScanHits]:
    for r in rules.MANAGER_RULES:
        try:
            st, offs = r.scan(data)
            return st, [(st, offs, r)]
        except LookupError:
            continue
    raise LookupError("manager gate signature not found")


def scan_cli(data: rules.ByteBuffer) -> tuple[str, ScanHits]:
    try:
        return _scan_rules(data, rules.CLI_X64_RULES, require_all=False)
    except LookupError:
        return _scan_rules(data, rules.CLI_ARM64_RULES, require_all=False)


def scan_backend(data: rules.ByteBuffer) -> tuple[str, ScanHits]:
    mgr_st, mgr_hits = scan_manager(data)
    is_x64 = any("x64" in r.name for _, _, r in mgr_hits)
    cli_group = rules.CLI_X64_RULES if is_x64 else rules.CLI_ARM64_RULES
    cli_st, cli_hits = _scan_rules(data, cli_group, require_all=False)
    states = {mgr_st, cli_st}
    overall = "patched" if states == {"patched"} else "unpatched" if states == {"unpatched"} else "partial"
    return overall, mgr_hits + cli_hits


def _transform_binary_with_rules(data: bytes, rule_group: tuple[rules.BinaryRule, ...], require_all: bool = False) -> tuple[bytes, str, list[str]]:
    status, hits = _scan_rules(data, rule_group, require_all=require_all)
    return _apply_hits(data, status, hits)


def transform_manager(data: bytes) -> tuple[bytes, str, list[str]]:
    status, hits = scan_manager(data)
    return _apply_hits(data, status, hits)


def transform_cli(data: bytes) -> tuple[bytes, str, list[str]]:
    status, hits = scan_cli(data)
    return _apply_hits(data, status, hits)


def transform_backend(data: bytes) -> tuple[bytes, str, list[str]]:
    status, hits = scan_backend(data)
    return _apply_hits(data, status, hits)


def transform_ide_main_js(content: str) -> tuple[str, str]:
    if rules.IDE_MAIN_DONE in content and not rules.IDE_MAIN_RE.search(content):
        return content, "patched"
    new_content, count = rules.IDE_MAIN_RE.subn(r"\1true", content)
    if not count:
        raise LookupError("IDE main.js signature not found")
    return new_content, "unpatched"


def transform_extension_js(content: str) -> tuple[str, str]:
    if rules.LOADER_MODERN_MARKER in content or (
        rules.LOADER_P1_INJECT in content and rules.LOADER_P2_DONE in content
    ):
        return content, "patched"

    modern = list(rules.LOADER_MODERN_RE.finditer(content))
    if len(modern) == 1 and "targetPathOverride:" in content and "[INSTALL] Initializing update check." in content:
        m = modern[0]
        var = m.group("target")
        guard = (
            rules.LOADER_MODERN_MARKER
            + f'if(require("fs").existsSync({var})&&require("fs").existsSync({var}+".bak"))return {var};'
        )
        return content[: m.end()] + guard + content[m.end() :], "unpatched"

    updated = content
    if rules.LOADER_P1_INJECT not in updated:
        m1 = rules.LOADER_P1_RE.search(updated)
        if m1:
            pos = m1.end(1)
        else:
            idx = updated.find(rules.LOADER_P1_ANCHOR)
            if idx == -1:
                raise LookupError("extension.js loader signature not found")
            pos = idx + len(rules.LOADER_P1_ANCHOR)
        updated = updated[:pos] + rules.LOADER_P1_INJECT + updated[pos:]

    if not rules.LOADER_P2_RE.search(updated) and rules.LOADER_P2_DONE not in updated:
        raise LookupError("extension.js channel check signature not found")
    updated = rules.LOADER_P2_RE.sub(rules.LOADER_P2_DONE, updated)
    return updated, "unpatched"


def _bundled_loader_path(main_js: Path) -> Path | None:
    p = main_js.parent.parent / "extensions" / "agy" / "vscode" / "extension.js"
    return p if p.is_file() else None


def _scan_binary_file(path: Path, scan_fn: ScanFn) -> tuple[str, list[str]]:
    if path.stat().st_size == 0:
        raise LookupError("empty binary")
    with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
        st, hits = scan_fn(mm)
        return st, [r.name for _, _, r in hits]


def _check_binary(path: Path | None, scan_fn: ScanFn) -> tuple[str, list[str]]:
    if not path or not path.is_file():
        return "missing", []
    try:
        return _scan_binary_file(path, scan_fn)
    except LookupError:
        return "unsupported", []
    except OSError:
        return "error", []


def _check_text(path: Path | None, fn: Callable[[str], tuple[str, str]]) -> str:
    if not path or not path.is_file():
        return "missing"
    try:
        _, st = fn(path.read_text(encoding="utf-8"))
        return st
    except LookupError:
        return "unsupported"
    except OSError:
        return "error"


def inspect_target(kind: str, raw_path: str = "") -> TargetStatus:
    if kind == "ide":
        main_js = locate.resolve_ide_main_js(raw_path) if raw_path else locate.find_ide_main_js()
        if not main_js:
            return TargetStatus("ide", None, "missing")
        ver = locate.read_ide_version(main_js)
        comps: dict[str, str] = {"IDE": _check_text(main_js, transform_ide_main_js)}
        loader = _bundled_loader_path(main_js)
        if loader:
            comps["bundled installer"] = _check_text(loader, transform_extension_js)
            agy_bin = locate.find_gemini_agy_binary()
            st, _ = _check_binary(agy_bin, scan_backend)
            comps["agy backend"] = st
        vals = set(comps.values())
        if vals == {"patched"}:
            overall = "patched"
        elif "unsupported" in vals:
            overall = "unsupported"
        elif vals <= {"unpatched", "missing"} and "unpatched" in vals:
            overall = "unpatched"
        elif "patched" in vals:
            overall = "partial"
        else:
            overall = next(iter(vals))
        return TargetStatus("ide", main_js, overall, version=ver, components=comps)

    if kind == "manager":
        mgr = locate.resolve_manager_binary(raw_path) if raw_path else locate.find_manager_binary()
        if not mgr:
            return TargetStatus("manager", None, "missing")
        ver = locate.read_manager_version(mgr)
        st, names = _check_binary(mgr, scan_manager)
        return TargetStatus("manager", mgr, st, version=ver, details=names)

    if kind == "cli":
        cli_bin = locate.resolve_cli_binary(raw_path) if raw_path else locate.find_cli_binary()
        if not cli_bin:
            return TargetStatus("cli", None, "missing")
        ver = locate.read_cli_version(cli_bin)
        st, names = _check_binary(cli_bin, scan_cli)
        return TargetStatus("cli", cli_bin, st, version=ver, details=names)

    if kind == "vscode":
        ext = locate.resolve_vscode_extension_js(raw_path) if raw_path else locate.find_vscode_extension_js()
        if not ext:
            return TargetStatus("vscode", None, "missing")
        ext_st = _check_text(ext, transform_extension_js)
        agy_bin = locate.find_gemini_agy_binary()
        bin_st, _ = _check_binary(agy_bin, scan_cli)
        comps = {"extension.js": ext_st, "agy backend": bin_st}
        vals = set(comps.values())
        if "unsupported" in vals:
            overall = "unsupported"
        elif ext_st == "patched" and bin_st in ("patched", "missing"):
            overall = "patched"
        elif "patched" in vals:
            overall = "partial"
        else:
            overall = ext_st
        return TargetStatus("vscode", ext, overall, components=comps)

    raise ValueError(f"Unknown target kind: {kind}")


def inspect_all_parallel(raw_paths: dict[str, str] | None = None) -> dict[str, TargetStatus]:
    paths = raw_paths or {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = {k: pool.submit(inspect_target, k, paths.get(k, "")) for k in PRODUCTS}
        return {k: fut.result() for k, fut in futs.items()}


def _patch_binary_file(
    path: Path,
    scan_fn: ScanFn,
    fn: Callable[[bytes], tuple[bytes, str, list[str]]],
    bak_suffix: str = ".bak",
) -> tuple[str, list[str]]:
    if fs_ops.is_file_locked(path):
        raise PermissionError(f"Файл занят другим процессом: {path}")
    st, names = _scan_binary_file(path, scan_fn)
    if st == "patched":
        return "patched", names
    raw = path.read_bytes()
    out, st, names = fn(raw)
    if st == "partial":
        bak = Path(str(path) + bak_suffix)
        if not bak.is_file():
            raise RuntimeError(f"Отсутствует бэкап оригинала для частичного патча: {bak}")
        bak_out, _, _ = fn(bak.read_bytes())
        if bak_out != out:
            raise RuntimeError(f"Бэкап {bak} не соответствует текущей версии файла")
    else:
        fs_ops.backup_file(path, bak_suffix)
    fs_ops.atomic_write(path, out)
    fs_ops.post_binary_fix(path)
    return "patched", names


def _patch_text_file(path: Path, fn: Callable[[str], tuple[str, str]], bak_suffix: str = ".bak") -> str:
    raw = path.read_text(encoding="utf-8")
    out, st = fn(raw)
    if st == "patched":
        return "patched"
    fs_ops.backup_file(path, bak_suffix)
    fs_ops.atomic_write(path, out.encode("utf-8"))
    return "patched"


def patch_target(kind: str, raw_path: str = "") -> TargetStatus:
    if kind == "ide":
        main_js = locate.resolve_ide_main_js(raw_path) if raw_path else locate.find_ide_main_js()
        if not main_js:
            raise FileNotFoundError("Antigravity IDE (main.js) не найден")
        install_root = main_js.parent.parent.parent.parent
        procs = fs_ops.running_processes_under(install_root)
        if procs:
            raise RuntimeError(f"Закройте Antigravity IDE перед патчем ({', '.join(procs)})")

        # Validate all signatures in memory before writing anything
        main_raw = main_js.read_text(encoding="utf-8")
        main_out, main_st = transform_ide_main_js(main_raw)
        loader = _bundled_loader_path(main_js)
        agy_bin = locate.find_gemini_agy_binary() if loader else None
        if loader and not agy_bin:
            raise FileNotFoundError("Не найден ~/.gemini/bin/agy.exe — запустите IDE один раз и закройте её")
        if loader and agy_bin:
            loader_raw = loader.read_text(encoding="utf-8")
            loader_out, loader_st = transform_extension_js(loader_raw)
            _patch_binary_file(agy_bin, scan_backend, transform_backend, ".bak")
            if loader_st != "patched":
                fs_ops.backup_file(loader, ".bak")
                fs_ops.atomic_write(loader, loader_out.encode("utf-8"))
        if main_st != "patched":
            fs_ops.backup_file(main_js, ".bak")
            fs_ops.atomic_write(main_js, main_out.encode("utf-8"))
        fs_ops.clear_ide_cache()
        return inspect_target("ide", str(main_js))

    if kind == "manager":
        mgr = locate.resolve_manager_binary(raw_path) if raw_path else locate.find_manager_binary()
        if not mgr:
            raise FileNotFoundError("Antigravity App (language_server) не найден")
        _patch_binary_file(mgr, scan_manager, transform_manager, ".bak")
        return inspect_target("manager", str(mgr))

    if kind == "cli":
        cli_bin = locate.resolve_cli_binary(raw_path) if raw_path else locate.find_cli_binary()
        if not cli_bin:
            raise FileNotFoundError("Antigravity CLI (agy / antigravity) не найден")
        _patch_binary_file(cli_bin, scan_cli, transform_cli, ".bak")
        return inspect_target("cli", str(cli_bin))

    if kind == "vscode":
        ext = locate.resolve_vscode_extension_js(raw_path) if raw_path else locate.find_vscode_extension_js()
        if not ext:
            raise FileNotFoundError("VS Code Extension (extension.js) не найдено")
        agy_bin = locate.find_gemini_agy_binary()
        if agy_bin:
            _patch_binary_file(agy_bin, scan_cli, transform_cli, ".bak")
        _patch_text_file(ext, transform_extension_js, ".bak")
        return inspect_target("vscode", str(ext))

    raise ValueError(f"Unknown target kind: {kind}")


def restore_target(kind: str, raw_path: str = "") -> TargetStatus:
    if kind == "ide":
        main_js = locate.resolve_ide_main_js(raw_path) if raw_path else locate.find_ide_main_js()
        if not main_js:
            raise FileNotFoundError("Antigravity IDE (main.js) не найден")
        install_root = main_js.parent.parent.parent.parent
        procs = fs_ops.running_processes_under(install_root)
        if procs:
            raise RuntimeError(f"Закройте Antigravity IDE перед восстановлением ({', '.join(procs)})")
        restored = fs_ops.restore_backup(main_js, ".bak")
        loader = _bundled_loader_path(main_js)
        if loader:
            restored = fs_ops.restore_backup(loader, ".bak") or restored
            agy_bin = locate.find_gemini_agy_binary()
            if agy_bin:
                if fs_ops.is_file_locked(agy_bin):
                    raise PermissionError(f"Файл занят другим процессом: {agy_bin}")
                restored = fs_ops.restore_backup(agy_bin, ".bak") or restored
                fs_ops.post_binary_fix(agy_bin)
        if not restored:
            raise FileNotFoundError("Резервные копии (.bak) не найдены")
        fs_ops.clear_ide_cache()
        return inspect_target("ide", str(main_js))

    if kind == "manager":
        mgr = locate.resolve_manager_binary(raw_path) if raw_path else locate.find_manager_binary()
        if not mgr:
            raise FileNotFoundError("Antigravity App (language_server) не найден")
        if fs_ops.is_file_locked(mgr):
            raise PermissionError(f"Файл занят другим процессом: {mgr}")
        if not fs_ops.restore_backup(mgr, ".bak"):
            raise FileNotFoundError("Резервная копия (.bak) не найдена")
        fs_ops.post_binary_fix(mgr)
        return inspect_target("manager", str(mgr))

    if kind == "cli":
        cli_bin = locate.resolve_cli_binary(raw_path) if raw_path else locate.find_cli_binary()
        if not cli_bin:
            raise FileNotFoundError("Antigravity CLI (agy / antigravity) не найден")
        if fs_ops.is_file_locked(cli_bin):
            raise PermissionError(f"Файл занят другим процессом: {cli_bin}")
        if not fs_ops.restore_backup(cli_bin, ".bak"):
            raise FileNotFoundError("Резервная копия (.bak) не найдена")
        fs_ops.post_binary_fix(cli_bin)
        return inspect_target("cli", str(cli_bin))

    if kind == "vscode":
        ext = locate.resolve_vscode_extension_js(raw_path) if raw_path else locate.find_vscode_extension_js()
        if not ext:
            raise FileNotFoundError("VS Code Extension (extension.js) не найдено")
        restored = fs_ops.restore_backup(ext, ".bak")
        agy_bin = locate.find_gemini_agy_binary()
        if agy_bin:
            restored = fs_ops.restore_backup(agy_bin, ".bak") or restored
            fs_ops.post_binary_fix(agy_bin)
        if not restored:
            raise FileNotFoundError("Резервные копии (.bak) не найдены")
        return inspect_target("vscode", str(ext))

    raise ValueError(f"Unknown target kind: {kind}")
