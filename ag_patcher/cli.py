import argparse
from dataclasses import asdict
import json
import os
import sys

from ag_patcher import __version__, engine, locate

LABELS = {
    "ide": "Antigravity IDE",
    "manager": "Antigravity App (2.0)",
    "cli": "Antigravity CLI",
    "vscode": "VS Code Extension",
}


def _setup_console() -> None:
    if os.name == "nt":
        os.system("chcp 65001 >nul")
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                try:
                    stream.reconfigure(encoding="utf-8", errors="replace")
                except Exception:
                    pass


def _print_status(st: engine.TargetStatus) -> None:
    ver = f" v{st.version}" if st.version else ""
    path_str = str(st.path) if st.path else "не найден"
    print(f"  [{st.status.upper():11s}] {LABELS[st.kind]}{ver}: {path_str}")
    for k, v in st.components.items():
        print(f"                  - {k}: {v}")
    if st.error:
        print(f"                  ! {st.error}")


def _run_batch(action: str, kinds: tuple[str, ...], path_override: str, as_json: bool) -> int:
    results = []
    exit_code = 0
    fn = {"check": engine.inspect_target, "patch": engine.patch_target, "restore": engine.restore_target}[action]
    for k in kinds:
        raw = path_override if len(kinds) == 1 else ""
        try:
            res = fn(k, raw)
        except FileNotFoundError:
            if len(kinds) > 1:
                res = engine.TargetStatus(k, None, "missing")
            else:
                res = engine.TargetStatus(k, None, "missing", error=f"{LABELS[k]} не найден")
                exit_code = 2
        except Exception as exc:
            res = engine.inspect_target(k, raw)
            res.error = str(exc)
            exit_code = 2
        results.append(res)
        if action == "check" and res.status in ("unpatched", "partial"):
            exit_code = max(exit_code, 1)
        elif action == "check" and res.status == "unsupported":
            exit_code = 2

    if as_json:
        payload = [{**asdict(r), "path": str(r.path) if r.path else None} for r in results]
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        for r in results:
            _print_status(r)
    return exit_code


def _interactive_menu() -> int:
    custom_paths = {k: "" for k in engine.PRODUCTS}
    while True:
        print(f"\n=== AGPatcher {__version__} ===")
        statuses = {k: engine.inspect_target(k, custom_paths[k]) for k in engine.PRODUCTS}
        for k in engine.PRODUCTS:
            _print_status(statuses[k])
        print("\n  [1] Применить патч ко всему найденному")
        print("  [2] Пропачить: Antigravity IDE")
        print("  [3] Пропачить: Antigravity App (2.0)")
        print("  [4] Пропачить: Antigravity CLI")
        print("  [5] Пропачить: VS Code Extension")
        print("  [6] Восстановить всё из бэкапов")
        print("  [7] Указать путь вручную")
        print("  [0] Выход")
        choice = input("\nВыбор > ").strip()
        if choice == "0":
            return 0
        if choice == "1":
            for k in engine.PRODUCTS:
                if statuses[k].status != "missing":
                    try:
                        res = engine.patch_target(k, custom_paths[k])
                        _print_status(res)
                    except Exception as exc:
                        print(f"  [!] {LABELS[k]}: {exc}")
        elif choice in ("2", "3", "4", "5"):
            k = engine.PRODUCTS[int(choice) - 2]
            try:
                res = engine.patch_target(k, custom_paths[k])
                _print_status(res)
            except Exception as exc:
                print(f"  [!] {LABELS[k]}: {exc}")
        elif choice == "6":
            for k in engine.PRODUCTS:
                if statuses[k].status != "missing":
                    try:
                        res = engine.restore_target(k, custom_paths[k])
                        _print_status(res)
                    except Exception as exc:
                        print(f"  [!] {LABELS[k]}: {exc}")
        elif choice == "7":
            print("  Тип: ide / manager / cli / vscode")
            k = input("  Тип > ").strip().lower()
            if k in custom_paths:
                custom_paths[k] = locate.clean_input_path(input("  Путь > "))


def main(argv: list[str] | None = None) -> int:
    _setup_console()
    parser = argparse.ArgumentParser(prog="AGPatcher", description="Универсальный патчер Antigravity")
    parser.add_argument("--cli", action="store_true", help="запустить консольный режим")
    parser.add_argument("action", nargs="?", choices=("check", "patch", "restore"), help="действие")
    parser.add_argument("--target", choices=engine.PRODUCTS, help="целевой продукт (по умолчанию все)")
    parser.add_argument("--path", default="", help="путь к файлу или папке установки")
    parser.add_argument("--json", action="store_true", help="вывод в JSON")
    args = parser.parse_args(argv)

    if not args.action:
        return _interactive_menu()
    kinds = (args.target,) if args.target else engine.PRODUCTS
    return _run_batch(args.action, kinds, args.path, args.json)
