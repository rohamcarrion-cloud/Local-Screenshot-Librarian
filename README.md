# Local Screenshot Librarian

Watch a local folder of PNG and JPG screenshots, import each file without
changing the original, create a thumbnail, run Tesseract OCR on this machine,
and browse the results in a React gallery.

The gallery can search OCR text, filter by screenshot date, add tags, and
reveal the original file in its folder.

Everything stays on this computer. There are no cloud OCR APIs and no remote
services.

## Requirements

- Python 3
- [Tesseract OCR](https://github.com/tesseract-ocr/tesseract) on `PATH`
  (English language data)
- Pillow (`python3-pil` or `pip install pillow`)
- Node.js only if you need to rebuild the gallery UI

## Run the gallery

From the repo root:

```bash
python3 librarian.py serve
```

Then open [http://127.0.0.1:8765](http://127.0.0.1:8765).

Choose a folder with **Browse** or by typing a path, then click **Watch folder**.
New PNG and JPG files in that folder are imported automatically. Originals are
only read.

Optional: start watching immediately:

```bash
python3 librarian.py serve --watch /path/to/screenshots
```

The server binds to localhost only.

## Rebuild the gallery UI

The built UI lives in `frontend/dist`. To rebuild it:

```bash
cd frontend
npm install
npm run build
```

## CLI

The original import and search commands still work:

```bash
python3 librarian.py import fixtures/sample-screenshot.png
python3 librarian.py search oak-table-receipt
python3 librarian.py engine
```

Add `--json` before the command for machine-readable output.

## Sample image

`fixtures/sample-screenshot.png` contains the readable line
`Search phrase: oak-table-receipt`.

```bash
python3 scripts/make_sample_screenshot.py
```

## Stored data

SQLite (`data/librarian.db`) keeps, for each screenshot:

- original path
- filename
- file size
- file date
- imported-at timestamp
- OCR text
- thumbnail path
- tags

Thumbnails are written under `data/thumbs/`. Original screenshots are never
rewritten, moved, or deleted.
