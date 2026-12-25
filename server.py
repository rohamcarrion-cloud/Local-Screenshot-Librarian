#!/usr/bin/env python3
"""Local-only HTTP server for the screenshot gallery and folder watcher."""

from __future__ import annotations

import json
import mimetypes
import os
import shutil
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from librarian import (
    ALLOWED_SUFFIXES,
    LibrarianError,
    add_tag,
    get_screenshot,
    get_setting,
    import_screenshot,
    list_screenshots,
    set_setting,
)

ROOT = Path(__file__).resolve().parent
FRONTEND_DIST = ROOT / "frontend" / "dist"
WATCH_KEY = "watch_folder"
POLL_SECONDS = 1.0


class WatchState:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.lock = threading.Lock()
        self.folder: Path | None = None
        self.last_error = ""
        self.last_import = ""
        self.pending_sizes: dict[str, int] = {}
        stored = get_setting(WATCH_KEY, db_path)
        if stored:
            path = Path(stored)
            if path.is_dir():
                self.folder = path.resolve()

    def snapshot(self) -> dict:
        with self.lock:
            folder = str(self.folder) if self.folder else ""
            return {
                "watch_folder": folder,
                "watching": bool(self.folder),
                "last_error": self.last_error,
                "last_import": self.last_import,
            }

    def set_folder(self, folder: Path) -> Path:
        resolved = folder.expanduser().resolve()
        if not resolved.is_dir():
            raise LibrarianError(f"Folder not found: {folder}")
        with self.lock:
            self.folder = resolved
            self.pending_sizes.clear()
            self.last_error = ""
        set_setting(WATCH_KEY, str(resolved), self.db_path)
        return resolved

    def scan_once(self) -> None:
        with self.lock:
            folder = self.folder
        if folder is None:
            return
        try:
            entries = list(folder.iterdir())
        except OSError as exc:
            with self.lock:
                self.last_error = str(exc)
            return

        seen: set[str] = set()
        for entry in entries:
            if not entry.is_file():
                continue
            if entry.suffix.lower() not in ALLOWED_SUFFIXES:
                continue
            key = str(entry.resolve())
            seen.add(key)
            try:
                stat = entry.stat()
                size = stat.st_size
            except OSError:
                continue
            previous = self.pending_sizes.get(key)
            self.pending_sizes[key] = size
            settled = (time.time() - stat.st_mtime) >= 1.0
            if size == 0:
                continue
            if previous is None and not settled:
                continue
            if previous is not None and previous != size:
                continue
            try:
                record = import_screenshot(entry, self.db_path)
            except LibrarianError as exc:
                with self.lock:
                    self.last_error = str(exc)
                continue
            if not record.get("already_imported"):
                with self.lock:
                    self.last_import = record["filename"]
                    self.last_error = ""

        stale = [key for key in self.pending_sizes if key not in seen]
        for key in stale:
            self.pending_sizes.pop(key, None)


WATCH: WatchState | None = None
DB_PATH: Path | None = None


def watch_loop(state: WatchState, stop: threading.Event) -> None:
    while not stop.is_set():
        state.scan_once()
        stop.wait(POLL_SECONDS)


def browse_folder(path_value: str) -> dict:
    if path_value.strip():
        current = Path(path_value).expanduser().resolve()
    else:
        current = Path.home().resolve()
    if not current.exists():
        raise LibrarianError(f"Path not found: {current}")
    if current.is_file():
        current = current.parent
    if not current.is_dir():
        raise LibrarianError(f"Not a folder: {current}")

    parent = str(current.parent) if current.parent != current else str(current)
    folders = []
    try:
        for child in sorted(current.iterdir(), key=lambda item: item.name.lower()):
            if child.is_dir() and not child.name.startswith("."):
                folders.append({"name": child.name, "path": str(child.resolve())})
    except OSError as exc:
        raise LibrarianError(str(exc)) from exc
    return {
        "path": str(current),
        "parent": parent,
        "folders": folders,
    }


def _desktop_env() -> dict[str, str]:
    env = os.environ.copy()
    env.setdefault("DISPLAY", ":1")
    return env


def _launch_detached(command: list[str]) -> None:
    subprocess.Popen(
        command,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        env=_desktop_env(),
    )


def reveal_original(record: dict) -> dict:
    """Show the original in its folder. Never rewrite, move, or delete it."""
    path = Path(record["original_path"])
    if not path.is_file():
        raise LibrarianError(f"Original file is missing: {path}")

    opened = False
    method = ""
    detail = ""
    folder = str(path.parent)
    file_uri = path.resolve().as_uri()

    # Prefer the desktop file manager so the original stays visible in its folder.
    # Opening the PNG itself often hands it to a browser, which may not show it.
    if shutil.which("dbus-send"):
        completed = subprocess.run(
            [
                "dbus-send",
                "--session",
                "--print-reply",
                "--dest=org.freedesktop.FileManager1",
                "/org/freedesktop/FileManager1",
                "org.freedesktop.FileManager1.ShowItems",
                f"array:string:{file_uri}",
                "string:",
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
            env=_desktop_env(),
        )
        if completed.returncode == 0:
            opened = True
            method = "file-manager"
        else:
            detail = (completed.stderr or completed.stdout or "").strip()

    if not opened:
        folder_commands = []
        if shutil.which("thunar"):
            folder_commands.append(["thunar", folder])
        if shutil.which("nautilus"):
            folder_commands.append(["nautilus", "--select", str(path)])
        if shutil.which("dolphin"):
            folder_commands.append(["dolphin", "--select", str(path)])
        if shutil.which("nemo"):
            folder_commands.append(["nemo", str(path)])
        if shutil.which("pcmanfm"):
            folder_commands.append(["pcmanfm", folder])
        if folder_commands:
            _launch_detached(folder_commands[0])
            opened = True
            method = folder_commands[0][0]
        elif shutil.which("xdg-open"):
            _launch_detached(["xdg-open", folder])
            opened = True
            method = "xdg-open-folder"

    return {
        "id": record["id"],
        "original_path": str(path),
        "filename": record["filename"],
        "folder": folder,
        "opened": opened,
        "method": method,
        "detail": detail,
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "LocalScreenshotLibrarian/1.0"

    def log_message(self, format: str, *args) -> None:
        sys_stderr = __import__("sys").stderr
        sys_stderr.write("%s - %s\n" % (self.address_string(), format % args))

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, payload: object) -> None:
        body = json.dumps(payload).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        if not raw:
            return {}
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise LibrarianError("JSON body must be an object.")
        return data

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        query = parse_qs(parsed.query)
        try:
            if path == "/api/status":
                assert WATCH is not None
                payload = WATCH.snapshot()
                payload["screenshots"] = len(list_screenshots(DB_PATH or Path(".")))
                self._json(200, payload)
                return
            if path == "/api/browse":
                folder = (query.get("path") or [""])[0]
                self._json(200, browse_folder(folder))
                return
            if path == "/api/screenshots":
                records = list_screenshots(
                    DB_PATH or Path("."),
                    query=(query.get("q") or [""])[0],
                    date_from=(query.get("date_from") or [""])[0],
                    date_to=(query.get("date_to") or [""])[0],
                    tag=(query.get("tag") or [""])[0],
                )
                self._json(200, records)
                return
            if path.startswith("/api/screenshots/"):
                self._handle_screenshot_get(path)
                return
            self._serve_static(path)
        except LibrarianError as exc:
            self._json(400, {"error": str(exc)})
        except Exception as exc:  # pragma: no cover - last-resort local error
            self._json(500, {"error": str(exc)})

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        try:
            if path == "/api/watch":
                body = self._read_json()
                folder = body.get("path") or ""
                assert WATCH is not None
                resolved = WATCH.set_folder(Path(str(folder)))
                WATCH.scan_once()
                payload = WATCH.snapshot()
                payload["watch_folder"] = str(resolved)
                self._json(200, payload)
                return
            parts = path.strip("/").split("/")
            if (
                len(parts) == 4
                and parts[0] == "api"
                and parts[1] == "screenshots"
                and parts[3] == "tags"
            ):
                screenshot_id = int(parts[2])
                body = self._read_json()
                record = add_tag(screenshot_id, str(body.get("tag") or ""), DB_PATH)
                self._json(200, record)
                return
            if (
                len(parts) == 4
                and parts[0] == "api"
                and parts[1] == "screenshots"
                and parts[3] == "reveal"
            ):
                screenshot_id = int(parts[2])
                record = get_screenshot(screenshot_id, DB_PATH)
                if record is None:
                    raise LibrarianError(f"Screenshot {screenshot_id} was not found.")
                self._json(200, reveal_original(record))
                return
            self._json(404, {"error": "Not found"})
        except (LibrarianError, ValueError, json.JSONDecodeError) as exc:
            self._json(400, {"error": str(exc)})
        except Exception as exc:  # pragma: no cover
            self._json(500, {"error": str(exc)})

    def _handle_screenshot_get(self, path: str) -> None:
        parts = path.strip("/").split("/")
        if len(parts) < 3:
            self._json(404, {"error": "Not found"})
            return
        screenshot_id = int(parts[2])
        record = get_screenshot(screenshot_id, DB_PATH)
        if record is None:
            self._json(404, {"error": "Screenshot not found"})
            return
        if len(parts) == 3:
            self._json(200, record)
            return
        if parts[3] == "thumb":
            thumb = record.get("thumbnail_path")
            if not thumb or not Path(thumb).is_file():
                raise LibrarianError("Thumbnail is missing.")
            self._send_file(Path(thumb), "image/jpeg")
            return
        if parts[3] == "original":
            original = Path(record["original_path"])
            if not original.is_file():
                raise LibrarianError("Original file is missing.")
            mime = mimetypes.guess_type(original.name)[0] or "application/octet-stream"
            self._send_file(original, mime)
            return
        self._json(404, {"error": "Not found"})

    def _send_file(self, path: Path, content_type: str) -> None:
        data = path.read_bytes()
        self._send(200, data, content_type)

    def _serve_static(self, path: str) -> None:
        if path == "/":
            target = FRONTEND_DIST / "index.html"
        else:
            relative = path.lstrip("/")
            target = (FRONTEND_DIST / relative).resolve()
            if FRONTEND_DIST.resolve() not in target.parents and target != FRONTEND_DIST.resolve():
                self._json(403, {"error": "Forbidden"})
                return
        if not FRONTEND_DIST.is_dir():
            message = (
                "Gallery build is missing. From the repo root run: "
                "cd frontend && npm install && npm run build"
            )
            self._send(503, message.encode("utf-8"), "text/plain; charset=utf-8")
            return
        if not target.is_file():
            fallback = FRONTEND_DIST / "index.html"
            if fallback.is_file() and not path.startswith("/api/"):
                target = fallback
            else:
                self._json(404, {"error": "Not found"})
                return
        mime = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        self._send_file(target, mime)


def serve(
    db_path: Path,
    host: str = "127.0.0.1",
    port: int = 8765,
    watch: Path | None = None,
) -> None:
    global WATCH, DB_PATH
    if host not in {"127.0.0.1", "localhost", "::1"}:
        raise LibrarianError("The gallery server only binds to localhost.")
    DB_PATH = db_path.expanduser().resolve()
    WATCH = WatchState(DB_PATH)
    if watch is not None:
        WATCH.set_folder(watch)

    stop = threading.Event()
    thread = threading.Thread(target=watch_loop, args=(WATCH, stop), daemon=True)
    thread.start()

    httpd = ThreadingHTTPServer((host, port), Handler)
    print(f"Local Screenshot Librarian on http://{host}:{port}")
    print(f"Database: {DB_PATH}")
    snapshot = WATCH.snapshot()
    if snapshot["watch_folder"]:
        print(f"Watching: {snapshot['watch_folder']}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping.")
    finally:
        stop.set()
        httpd.server_close()


if __name__ == "__main__":
    serve(Path("data") / "librarian.db")
