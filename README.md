# Local Screenshot Librarian

Local proof of concept: import one PNG or JPG screenshot, run OCR on this
machine, store the text and basic metadata in SQLite, then find the record
by searching that text.

The original image is only read. Import does not rewrite, move, or delete it.

This repo does not include the later gallery, folder watcher, thumbnails,
tags, or date filters.

## Requirements

- Python 3
- [Tesseract OCR](https://github.com/tesseract-ocr/tesseract) installed locally
  (`tesseract` on `PATH`, English language data)
- Pillow only if you regenerate the sample image (`python3-pil` or `pip install pillow`)

No cloud OCR APIs. No network services.

## Commands

Import one screenshot (creates `data/librarian.db` if needed):

```bash
python3 librarian.py import fixtures/sample-screenshot.png
```

Search stored OCR text:

```bash
python3 librarian.py search oak-table-receipt
```

Print the local OCR engine version:

```bash
python3 librarian.py engine
```

Add `--json` before the command for machine-readable output a later gallery
can parse:

```bash
python3 librarian.py --json import fixtures/sample-screenshot.png
python3 librarian.py --json search oak-table-receipt
```

Use another database path with `--db`.

## Sample image

`fixtures/sample-screenshot.png` contains the readable line
`Search phrase: oak-table-receipt`.

To regenerate it:

```bash
python3 scripts/make_sample_screenshot.py
```

## Stored fields

Each import writes one SQLite row with:

- original path
- filename
- file size
- imported-at timestamp (UTC)
- OCR text
