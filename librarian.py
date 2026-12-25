#!/usr/bin/env python3
"""Local screenshot librarian: import, OCR, SQLite index, search, thumbnails, tags.

The original image is only read. Import never rewrites, moves, or deletes it.
A later gallery can call the CLI or the local serve command.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ALLOWED_SUFFIXES = {".png", ".jpg", ".jpeg"}
DEFAULT_DB = Path("data") / "librarian.db"
THUMB_MAX = 320


class LibrarianError(Exception):
    """Recoverable import or lookup failure."""


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def local_date_from_mtime(mtime: float) -> str:
    return datetime.fromtimestamp(mtime).astimezone().date().isoformat()


def mtime_iso(mtime: float) -> str:
    return (
        datetime.fromtimestamp(mtime, timezone.utc)
        .replace(microsecond=0)
        .isoformat()
    )


def thumb_dir_for(db_path: Path) -> Path:
    return db_path.expanduser().resolve().parent / "thumbs"


def connect(db_path: Path) -> sqlite3.Connection:
    db_path = db_path.expanduser()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS screenshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            original_path TEXT NOT NULL,
            filename TEXT NOT NULL,
            file_size INTEGER NOT NULL,
            imported_at TEXT NOT NULL,
            ocr_text TEXT NOT NULL
        )
        """
    )
    _migrate(conn)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_screenshots_ocr_text ON screenshots(ocr_text)"
    )
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_screenshots_original_path "
        "ON screenshots(original_path)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_screenshots_file_date ON screenshots(file_date)"
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS screenshot_tags (
            screenshot_id INTEGER NOT NULL,
            tag TEXT NOT NULL,
            PRIMARY KEY (screenshot_id, tag),
            FOREIGN KEY (screenshot_id) REFERENCES screenshots(id) ON DELETE CASCADE
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """
    )
    conn.commit()
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    columns = {
        row["name"] for row in conn.execute("PRAGMA table_info(screenshots)").fetchall()
    }
    additions = {
        "file_mtime": "TEXT",
        "file_date": "TEXT",
        "thumbnail_path": "TEXT",
    }
    for name, decl in additions.items():
        if name not in columns:
            conn.execute(f"ALTER TABLE screenshots ADD COLUMN {name} {decl}")

    rows = conn.execute(
        """
        SELECT id, original_path, imported_at, file_mtime, file_date
        FROM screenshots
        """
    ).fetchall()
    for row in rows:
        file_mtime = row["file_mtime"]
        file_date = row["file_date"]
        if file_mtime and file_date:
            continue
        path = Path(row["original_path"])
        if path.is_file():
            mtime = path.stat().st_mtime
            file_mtime = file_mtime or mtime_iso(mtime)
            file_date = file_date or local_date_from_mtime(mtime)
        else:
            imported = row["imported_at"] or utc_now()
            file_mtime = file_mtime or imported
            file_date = file_date or imported[:10]
        conn.execute(
            "UPDATE screenshots SET file_mtime = ?, file_date = ? WHERE id = ?",
            (file_mtime, file_date, row["id"]),
        )


def require_tesseract() -> str:
    try:
        completed = subprocess.run(
            ["tesseract", "--version"],
            check=True,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError as exc:
        raise LibrarianError(
            "tesseract is not installed. Install the local tesseract-ocr package."
        ) from exc
    except subprocess.CalledProcessError as exc:
        raise LibrarianError(f"tesseract failed: {exc.stderr or exc.stdout}") from exc
    first_line = (completed.stdout or completed.stderr).splitlines()[0]
    return first_line.strip()


def run_ocr(image_path: Path) -> str:
    """Read the image with Tesseract. Output goes to stdout only."""
    completed = subprocess.run(
        ["tesseract", str(image_path), "stdout", "-l", "eng"],
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "unknown error").strip()
        raise LibrarianError(f"OCR failed for {image_path}: {detail}")
    return completed.stdout.strip()


def make_thumbnail(image_path: Path, dest: Path) -> Path:
    from PIL import Image

    dest.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(image_path) as image:
        image = image.convert("RGB")
        image.thumbnail((THUMB_MAX, THUMB_MAX))
        image.save(dest, format="JPEG", quality=85)
    return dest


def _tags_for(conn: sqlite3.Connection, screenshot_id: int) -> list[str]:
    rows = conn.execute(
        """
        SELECT tag FROM screenshot_tags
        WHERE screenshot_id = ?
        ORDER BY tag COLLATE NOCASE
        """,
        (screenshot_id,),
    ).fetchall()
    return [row["tag"] for row in rows]


def record_from_row(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    record = dict(row)
    record["tags"] = _tags_for(conn, row["id"])
    return record


def get_screenshot(screenshot_id: int, db_path: Path) -> dict | None:
    with connect(db_path) as conn:
        row = conn.execute(
            """
            SELECT id, original_path, filename, file_size, file_mtime, file_date,
                   imported_at, ocr_text, thumbnail_path
            FROM screenshots
            WHERE id = ?
            """,
            (screenshot_id,),
        ).fetchone()
        if row is None:
            return None
        return record_from_row(conn, row)


def find_by_original_path(original_path: str, db_path: Path) -> dict | None:
    with connect(db_path) as conn:
        row = conn.execute(
            """
            SELECT id, original_path, filename, file_size, file_mtime, file_date,
                   imported_at, ocr_text, thumbnail_path
            FROM screenshots
            WHERE original_path = ?
            """,
            (original_path,),
        ).fetchone()
        if row is None:
            return None
        return record_from_row(conn, row)


def import_screenshot(image_path: Path, db_path: Path) -> dict:
    resolved = image_path.expanduser().resolve()
    if not resolved.is_file():
        raise LibrarianError(f"Image not found: {image_path}")
    suffix = resolved.suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise LibrarianError(f"Unsupported file type {suffix!r}. Use PNG or JPG.")
    if not os.access(resolved, os.R_OK):
        raise LibrarianError(f"Image is not readable: {resolved}")

    existing = find_by_original_path(str(resolved), db_path)
    if existing is not None:
        if not existing.get("thumbnail_path") or not Path(
            existing["thumbnail_path"]
        ).is_file():
            thumb = thumb_dir_for(db_path) / f"{existing['id']}.jpg"
            make_thumbnail(resolved, thumb)
            with connect(db_path) as conn:
                conn.execute(
                    "UPDATE screenshots SET thumbnail_path = ? WHERE id = ?",
                    (str(thumb), existing["id"]),
                )
            existing = get_screenshot(existing["id"], db_path) or existing
        existing["already_imported"] = True
        return existing

    before = resolved.stat()
    ocr_text = run_ocr(resolved)
    after = resolved.stat()
    if (
        before.st_size != after.st_size
        or before.st_mtime_ns != after.st_mtime_ns
        or before.st_ino != after.st_ino
    ):
        raise LibrarianError(
            "Original file changed during import; aborting without storing a record."
        )

    imported_at = utc_now()
    record = {
        "original_path": str(resolved),
        "filename": resolved.name,
        "file_size": before.st_size,
        "file_mtime": mtime_iso(before.st_mtime),
        "file_date": local_date_from_mtime(before.st_mtime),
        "imported_at": imported_at,
        "ocr_text": ocr_text,
        "thumbnail_path": None,
        "already_imported": False,
    }

    with connect(db_path) as conn:
        cursor = conn.execute(
            """
            INSERT INTO screenshots (
                original_path, filename, file_size, file_mtime, file_date,
                imported_at, ocr_text, thumbnail_path
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record["original_path"],
                record["filename"],
                record["file_size"],
                record["file_mtime"],
                record["file_date"],
                record["imported_at"],
                record["ocr_text"],
                None,
            ),
        )
        record["id"] = cursor.lastrowid

    thumb = thumb_dir_for(db_path) / f"{record['id']}.jpg"
    make_thumbnail(resolved, thumb)
    with connect(db_path) as conn:
        conn.execute(
            "UPDATE screenshots SET thumbnail_path = ? WHERE id = ?",
            (str(thumb), record["id"]),
        )
    stored = get_screenshot(record["id"], db_path)
    if stored is None:
        raise LibrarianError("Import stored a record that could not be read back.")
    stored["already_imported"] = False
    return stored


def escape_like(value: str) -> str:
    return (
        value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    )


def search_screenshots(query: str, db_path: Path) -> list[dict]:
    if not query.strip():
        raise LibrarianError("Search query cannot be empty.")
    if not db_path.expanduser().is_file():
        raise LibrarianError(
            f"Database not found: {db_path}. Import a screenshot first."
        )
    return list_screenshots(db_path, query=query)


def list_screenshots(
    db_path: Path,
    query: str = "",
    date_from: str = "",
    date_to: str = "",
    tag: str = "",
) -> list[dict]:
    db_path = db_path.expanduser()
    if not db_path.is_file():
        return []

    clauses = ["1 = 1"]
    params: list[object] = []
    if query.strip():
        clauses.append("ocr_text LIKE ? ESCAPE '\\'")
        params.append(f"%{escape_like(query.strip())}%")
    if date_from.strip():
        clauses.append("file_date >= ?")
        params.append(date_from.strip())
    if date_to.strip():
        clauses.append("file_date <= ?")
        params.append(date_to.strip())
    if tag.strip():
        clauses.append(
            """
            id IN (
                SELECT screenshot_id FROM screenshot_tags
                WHERE tag = ? COLLATE NOCASE
            )
            """
        )
        params.append(tag.strip())

    sql = f"""
        SELECT id, original_path, filename, file_size, file_mtime, file_date,
               imported_at, ocr_text, thumbnail_path
        FROM screenshots
        WHERE {' AND '.join(clauses)}
        ORDER BY file_mtime DESC, id DESC
    """
    with connect(db_path) as conn:
        rows = conn.execute(sql, params).fetchall()
        return [record_from_row(conn, row) for row in rows]


def add_tag(screenshot_id: int, tag: str, db_path: Path) -> dict:
    cleaned = " ".join(tag.split())
    if not cleaned:
        raise LibrarianError("Tag cannot be empty.")
    if get_screenshot(screenshot_id, db_path) is None:
        raise LibrarianError(f"Screenshot {screenshot_id} was not found.")
    with connect(db_path) as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO screenshot_tags (screenshot_id, tag)
            VALUES (?, ?)
            """,
            (screenshot_id, cleaned),
        )
    record = get_screenshot(screenshot_id, db_path)
    if record is None:
        raise LibrarianError(f"Screenshot {screenshot_id} was not found.")
    return record


def get_setting(key: str, db_path: Path) -> str | None:
    with connect(db_path) as conn:
        row = conn.execute(
            "SELECT value FROM settings WHERE key = ?", (key,)
        ).fetchone()
    return None if row is None else row["value"]


def set_setting(key: str, value: str, db_path: Path) -> None:
    with connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO settings (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, value),
        )


def print_record(record: dict, as_json: bool) -> None:
    if as_json:
        print(json.dumps(record, indent=2))
        return
    print(f"id: {record['id']}")
    print(f"original_path: {record['original_path']}")
    print(f"filename: {record['filename']}")
    print(f"file_size: {record['file_size']}")
    if record.get("file_date"):
        print(f"file_date: {record['file_date']}")
    print(f"imported_at: {record['imported_at']}")
    if record.get("thumbnail_path"):
        print(f"thumbnail_path: {record['thumbnail_path']}")
    if record.get("tags"):
        print(f"tags: {', '.join(record['tags'])}")
    print("ocr_text:")
    print(record["ocr_text"])


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Local screenshot librarian (Tesseract + SQLite)."
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=DEFAULT_DB,
        help=f"SQLite database path (default: {DEFAULT_DB})",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print machine-readable JSON.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    import_parser = sub.add_parser("import", help="Import one PNG or JPG screenshot.")
    import_parser.add_argument("image", type=Path, help="Path to the original image.")

    search_parser = sub.add_parser("search", help="Search stored OCR text.")
    search_parser.add_argument("query", help="Substring to find in stored OCR text.")

    sub.add_parser("engine", help="Print the local OCR engine version.")

    serve_parser = sub.add_parser(
        "serve", help="Run the local gallery and folder watcher."
    )
    serve_parser.add_argument("--host", default="127.0.0.1")
    serve_parser.add_argument("--port", type=int, default=8765)
    serve_parser.add_argument(
        "--watch",
        type=Path,
        help="Folder to watch immediately after the server starts.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    db_path = args.db.expanduser()

    try:
        if args.command == "engine":
            print(require_tesseract())
            return 0

        if args.command == "import":
            require_tesseract()
            record = import_screenshot(args.image, db_path)
            print_record(record, args.json)
            return 0

        if args.command == "search":
            matches = search_screenshots(args.query, db_path)
            if args.json:
                print(json.dumps(matches, indent=2))
            elif not matches:
                print("No matches.")
            else:
                for index, record in enumerate(matches):
                    if index:
                        print("---")
                    print_record(record, as_json=False)
            return 0 if matches else 1

        if args.command == "serve":
            from server import serve

            require_tesseract()
            serve(db_path=db_path, host=args.host, port=args.port, watch=args.watch)
            return 0
    except LibrarianError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    parser.error(f"Unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
