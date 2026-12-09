# Header comparison regression crops

Grayscale crops from the existing `phone_photos` fixtures after
`rectify_table_plane` → `preprocess_page(deskew=False)` → `detect_grid`.
The inset is the same 8% used by `read_header`; no letters or strokes are retouched.

- `photo_mixed_comparisons.png`: card02_straight, lower interval header,
  `20 < L ≤ 40 мм`. Exercises a strict and an inclusive sign in one label,
  including the inaccurate Tesseract `$` bounding box.
- `photo_joined_comparison.png`: card02_tilted, lower header `L ≤ 20 мм`.
  The bar touches the angle; OCR can emit `<20` as one word.

The tests also mirror the glyph to cover ≥, rotate the real strict sign, and
check unrelated glyphs. These fixtures are test evidence only; production code
uses analytic stroke geometry and never loads these files.
