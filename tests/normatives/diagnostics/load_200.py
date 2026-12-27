"""Run a reproducible 200-frame TIFF through the production OCR export."""
import csv
import json
import logging
from pathlib import Path
import threading
import time
from unittest.mock import patch

import psutil

from norm_importer.cli import process_single_file
from norm_importer.schema import NormDocDocument
from normdoc2json import ocr
from tests.test_ocr_real import sample


def run(folder):
    """Measure resident memory of the Python process and its live descendants."""
    folder.mkdir(parents=True, exist_ok=True)
    source = folder / "load.tiff"
    image = sample()
    image.save(source, save_all=True, append_images=(image for _ in range(199)),
               compression="tiff_deflate", dpi=(300, 300))
    process = psutil.Process()
    done = threading.Event()
    start = time.perf_counter()
    samples = []
    pages = []
    iterate = ocr.iter_ocr_pages

    def monitor():
        while not done.is_set():
            rss = process.memory_info().rss
            total = rss
            for child in process.children(recursive=True):
                try:
                    total += child.memory_info().rss
                except psutil.NoSuchProcess:
                    pass
            samples.append((time.perf_counter()-start, rss, total))
            done.wait(.1)

    def measured(*args, **kwargs):
        previous = time.perf_counter()
        for page in iterate(*args, **kwargs):
            now = time.perf_counter()
            pages.append((page.page_number, now-previous, process.memory_info().rss))
            if len(pages) % 20 == 0:
                print(len(pages), round(now-start, 2), flush=True)
            yield page
            previous = now

    thread = threading.Thread(target=monitor)
    thread.start()
    try:
        with patch.object(ocr, "iter_ocr_pages", measured):
            doc = process_single_file(source, "rus+eng", False, logging.getLogger(__name__))
            doc.to_json_file(str(folder / "export.json"))
    finally:
        done.set()
        thread.join()
        for name, header, rows in (("memory", ["seconds","rss","tree_rss"], samples),
                                   ("pages", ["page","seconds","rss"], pages)):
            with (folder / (name+".csv")).open("w", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(header)
                writer.writerows(rows)
    doc = NormDocDocument.model_validate_json((folder / "export.json").read_bytes())
    valid = sum(card.table_grid.values_matrix == [[.28, 0], [.45, .88]] for card in doc.cards)
    summary = dict(pages=len(pages), cards=len(doc.cards), correct=valid,
                   seconds=round(time.perf_counter()-start, 3),
                   max_page_seconds=round(max(p[1] for p in pages), 3),
                   peak_tree_mib=round(max(p[2] for p in samples)/2**20, 2),
                   peak_python_mib=round(max(p[1] for p in samples)/2**20, 2),
                   review=doc.source_metadata.requires_manual_review)
    (folder / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf8")
    print(summary)
    assert [p[0] for p in pages] == list(range(1,201))
    assert len(doc.cards) == valid == 200


if __name__ == "__main__":
    logging.disable(logging.WARNING)
    run(Path("reports/stage3/load"))
