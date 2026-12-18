"""Start the local HUNT-AI web application."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from contextlib import contextmanager
from pathlib import Path

from core.config import load_settings, project_root
from webapp import create_app


@contextmanager
def process_lock(data_dir: Path):
    """Prevent accidental duplicate local servers where advisory locks exist."""
    data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock_file = (data_dir / "hunt-ai.lock").open("a+", encoding="utf-8")
    try:
        os.chmod(lock_file.name, 0o600)
    except OSError:
        pass
    try:
        try:
            import fcntl
        except ImportError:
            fcntl = None
        if fcntl is not None:
            try:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError("HUNT-AI already appears to be running.") from exc
        yield
    finally:
        if "fcntl" in locals() and fcntl is not None:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
        lock_file.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run HUNT-AI v4 JARVIS on this device.")
    parser.add_argument("--check", action="store_true", help="Print configuration and device diagnostics, then exit.")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    root = project_root()
    settings = load_settings(root / "config" / "settings.json")
    app_settings = settings.get("app") if isinstance(settings.get("app"), dict) else {}
    home = Path(os.environ.get("HUNT_HOME", Path.home() / ".hunt-ai")).expanduser()
    if args.check:
        from core.diagnostics import diagnostics

        print(diagnostics(settings, home))
        return 0

    host = app_settings.get("host", "127.0.0.1")
    if host != "127.0.0.1":
        print("Refusing to bind outside loopback; configure app.host as 127.0.0.1.", file=sys.stderr)
        return 2
    try:
        port = int(app_settings.get("port", 8765))
        if not 1 <= port <= 65535:
            raise ValueError
    except (TypeError, ValueError):
        print("Invalid app.port in settings; expected an integer from 1 to 65535.", file=sys.stderr)
        return 2
    try:
        with process_lock(home):
            app = create_app(settings=settings, data_dir=home)
            logging.info("HUNT-AI v4 JARVIS listening at http://%s:%d", host, port)
            pairing_code = app.extensions["hunt_services"]["bridge_auth"]["pairing_code"]
            if pairing_code:
                logging.info("Android companion pairing code (one time): %s", pairing_code)
            app.run(host=host, port=port, debug=False, threaded=True, use_reloader=False)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"HUNT-AI could not start: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        logging.info("HUNT-AI stopped.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

