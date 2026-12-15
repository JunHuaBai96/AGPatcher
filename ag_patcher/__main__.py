import os
import sys

CLI_ARGS = {"--cli", "check", "patch", "restore", "-h", "--help"}


def _attach_console() -> None:
    if os.name != "nt" or sys.stdout is not None:
        return
    import ctypes
    k32 = ctypes.windll.kernel32
    if k32.GetConsoleWindow() == 0:
        if not k32.AttachConsole(-1):
            k32.AllocConsole()
        sys.stdin = open("CONIN$", "r", encoding="utf-8", errors="replace")
        sys.stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace")
        sys.stderr = open("CONOUT$", "w", encoding="utf-8", errors="replace")


def main() -> int:
    if any(arg in CLI_ARGS for arg in sys.argv[1:]):
        _attach_console()
        from ag_patcher.cli import main as cli_main
        return cli_main()

    from ag_patcher.gui import run_gui
    return run_gui()


if __name__ == "__main__":
    sys.exit(main())
