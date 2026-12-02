"""Start LitManager.

    pythonw run.py            desktop app (also runs the library service on this computer)
    pythonw run.py --tray     start in the system tray (used when starting with Windows)
    python  run.py --service  service only, no window
"""
import sys


def _redirect_output():
    """pythonw has no console; send output to a log file so nothing breaks and errors are kept."""
    if sys.stdout is None or sys.stderr is None:
        from litman import config
        try:
            config.DATA_DIR.mkdir(parents=True, exist_ok=True)
            log = open(config.DATA_DIR / "litman.log", "a", encoding="utf-8", buffering=1)
        except OSError:
            import os
            log = open(os.devnull, "w")
        sys.stdout = sys.stdout or log
        sys.stderr = sys.stderr or log


def main():
    _redirect_output()
    if "--service" in sys.argv:
        import uvicorn
        from litman import config
        print(f"LitManager service on http://127.0.0.1:{config.PORT}  (library: {config.LIBRARY_DIR})")
        uvicorn.run("litman.server:app", host="127.0.0.1", port=config.PORT, log_level="warning")
        return 0
    from litman.ui.app import main as ui_main
    return ui_main()


if __name__ == "__main__":
    sys.exit(main())
