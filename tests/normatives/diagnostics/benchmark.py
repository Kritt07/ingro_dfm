"""Measure single-page conversion, preserving the inputs and exports for review."""
from collections import Counter
from contextlib import ExitStack
import json
import logging
from pathlib import Path
import sys
from time import perf_counter
from unittest.mock import patch

from normdoc2json import ocr, ocr_tables

from .diagnose import extract_page
from norm_importer.cli import process_single_file


def timed(totals, key, function):
    """Accumulate wall time including external processes."""
    def call(*args, **kwargs):
        start = perf_counter()
        try:
            return function(*args, **kwargs)
        finally:
            totals[key] += perf_counter() - start
    return call


def measure(folder):
    """Time the normal conversion and JSON write, excluding fixture extraction."""
    logging.basicConfig(level=logging.ERROR)
    results = {}
    for number in (44, 43, 48, 50, 77):
        target = folder / str(number)
        target.mkdir(parents=True, exist_ok=True)
        source = extract_page(target, number, None)
        totals = Counter()
        with ExitStack() as stack:
            for name in ("orient_page", "rectify_table_plane", "preprocess_page", "detect_grid",
                         "recognize_cells", "reconstruct_tables"):
                stack.enter_context(patch.object(ocr, name, timed(totals, name, getattr(ocr, name))))
            stack.enter_context(patch.object(ocr_tables, "refine_numeric_cells",
                                             timed(totals, "retry", ocr_tables.refine_numeric_cells)))
            stack.enter_context(patch.object(ocr.TesseractEngine, "recognize",
                                             timed(totals, "recognize", ocr.TesseractEngine.recognize)))
            start = perf_counter()
            document = process_single_file(source, "rus+eng", False, logging.getLogger(__name__))
        writing = perf_counter()
        output = target / "export.json"
        document.to_json_file(str(output))
        elapsed = perf_counter() - start
        # Retry calls nest in recognize_cells. Tesseract timing includes
        # retries and is reported separately, never added to the total.
        totals["write_json"] = perf_counter() - writing
        totals["recognize_cells"] -= totals["retry"]
        data = json.loads(output.read_text(encoding="utf-8"))
        grids = [card["table_grid"] for card in data["cards"]]
        results[number] = dict(seconds=round(elapsed, 3),
                               timing_s={k: round(v, 4) for k, v in totals.items()},
                               shapes=[[len(g["rows_range"]), len(g["cols_range"])] for g in grids],
                               review=data["source_metadata"]["requires_manual_review"])
        print(number, results[number], flush=True)
        (folder / "summary.json").write_text(json.dumps(results, indent=2), encoding="utf-8")


if __name__ == "__main__":
    measure(Path(sys.argv[1]))
