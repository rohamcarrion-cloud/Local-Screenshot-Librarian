#!/usr/bin/env python3
"""Tiny local CLI: import a screenshot, OCR it, store metadata, search text.

Later a gallery can call these commands. This proof of concept has no
network services and never rewrites, moves, or deletes the original image.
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


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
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
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_screenshots_ocr_text ON screenshots(ocr_text)"
    )
    return conn


def require_tesseract() -> str:
    try:
        completed = subprocess.run(
            ["tesseract", "--version"],
            check=True,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError as exc:
        raise SystemExit(
            "tesseract is not installed. Install the local tesseract-ocr package."
        ) from exc
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f"tesseract failed: {exc.stderr or exc.stdout}") from exc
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
        raise SystemExit(f"OCR failed for {image_path}: {detail}")
    return completed.stdout.strip()


def import_screenshot(image_path: Path, db_path: Path) -> dict:
    resolved = image_path.expanduser().resolve()
    if not resolved.is_file():
        raise SystemExit(f"Image not found: {image_path}")
    suffix = resolved.suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise SystemExit(
            f"Unsupported file type {suffix!r}. Use PNG or JPG."
        )

    # Confirm the file is readable without opening it for write.
    if not os.access(resolved, os.R_OK):
        raise SystemExit(f"Image is not readable: {resolved}")

    before = resolved.stat()
    ocr_text = run_ocr(resolved)
    after = resolved.stat()
    if (
        before.st_size != after.st_size
        or before.st_mtime_ns != after.st_mtime_ns
        or before.st_ino != after.st_ino
    ):
        raise SystemExit(
            "Original file changed during import; aborting without storing a record."
        )

    imported_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    record = {
        "original_path": str(resolved),
        "filename": resolved.name,
        "file_size": before.st_size,
        "imported_at": imported_at,
        "ocr_text": ocr_text,
    }

    with connect(db_path) as conn:
        cursor = conn.execute(
            """
            INSERT INTO screenshots (
                original_path, filename, file_size, imported_at, ocr_text
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (
                record["original_path"],
                record["filename"],
                record["file_size"],
                record["imported_at"],
                record["ocr_text"],
            ),
        )
        record["id"] = cursor.lastrowid

    return record


def search_screenshots(query: str, db_path: Path) -> list[dict]:
    if not query.strip():
        raise SystemExit("Search query cannot be empty.")
    if not db_path.is_file():
        raise SystemExit(f"Database not found: {db_path}. Import a screenshot first.")

    pattern = f"%{query}%"
    with connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT id, original_path, filename, file_size, imported_at, ocr_text
            FROM screenshots
            WHERE ocr_text LIKE ?
            ORDER BY id
            """,
            (pattern,),
        ).fetchall()
    return [dict(row) for row in rows]


def print_record(record: dict, as_json: bool) -> None:
    if as_json:
        print(json.dumps(record, indent=2))
        return
    print(f"id: {record['id']}")
    print(f"original_path: {record['original_path']}")
    print(f"filename: {record['filename']}")
    print(f"file_size: {record['file_size']}")
    print(f"imported_at: {record['imported_at']}")
    print("ocr_text:")
    print(record["ocr_text"])


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Local screenshot OCR proof of concept (Tesseract + SQLite)."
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
        help="Print machine-readable JSON (useful for a later gallery).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    import_parser = sub.add_parser("import", help="Import one PNG or JPG screenshot.")
    import_parser.add_argument("image", type=Path, help="Path to the original image.")

    search_parser = sub.add_parser("search", help="Search stored OCR text.")
    search_parser.add_argument("query", help="Substring to find in stored OCR text.")

    sub.add_parser("engine", help="Print the local OCR engine version.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    db_path = args.db.expanduser()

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

    parser.error(f"Unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
