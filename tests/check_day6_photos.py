"""Audit raw OCR separately from semantic output; never substitute reference data."""
import argparse
import json
import logging
import time
from pathlib import Path
from unittest.mock import patch

from normdoc2json.ocr import iter_ocr_pages, ocr_document
from normdoc2json.table_context import assign_table_context, ocr_text_lines
from norm_importer.cli import _enrich_ocr_document_notes
from tests.check_day5_photos import numeric


def normalize(text):
    return ' '.join(text.split())


def audit(output, folder=None, pattern='*.jpg'):
    references = Path(__file__).parent / 'fixtures/phone_photos'
    folder = folder or references
    expected = json.loads((references / 'expected.json').read_text(encoding='utf-8'))
    context_ref = json.loads((references / 'expected_context.json').read_text(encoding='utf-8'))
    results = []
    paths = sorted(folder.glob(pattern))
    if not paths:
        raise ValueError(f'No inputs matching {pattern} in {folder}')
    for path in paths:
        start = time.perf_counter()
        pages = list(iter_ocr_pages(path))
        seconds = time.perf_counter() - start
        key = path.stem.split('_')[0]
        ref = expected[key]
        tables = [t for p in pages for t in p.tables]
        raw = tables[0].values if len(tables) == 1 else []
        correct = total = 0
        for r, row in enumerate(ref['values']):
            if r < ref['header_rows']:
                continue
            for c, value in enumerate(row[1:], 1):
                if numeric(value) is None:
                    continue
                total += 1
                correct += r < len(raw) and c < len(raw[r]) and numeric(raw[r][c]) == numeric(value)
        contexts = [context for p in pages
                    for context in assign_table_context(p.tables, ocr_text_lines(p.blocks))[0]]
        headers = [line for context in contexts for line in context.header_lines]
        notes = [line for context in contexts for line in context.note_lines]
        # Reuse the same OCR evidence for the production semantic handoff.
        with patch('normdoc2json.ocr.iter_ocr_pages', return_value=iter(pages)):
            doc = _enrich_ocr_document_notes(ocr_document(path))
        expected_cols = (["Открытый паз | L ≤ 20 мм", "Открытый паз | 20 < L ≤ 40 мм",
                          "Закрытый паз | L ≤ 20 мм", "Закрытый паз | 20 < L ≤ 40 мм"]
                         if key == 'card02' else [10., 20., 30., 50.] if key == 'card01'
                         else [10., 20., 30., 40., 60.])
        expected_rows = [float(row[0]) for row in ref['values'][ref['header_rows']:]]
        grid = doc.cards[0].table_grid
        axes_match = (len(doc.cards) == 1 and grid.rows_range == expected_rows
                      and grid.cols_range == expected_cols and grid.col_param_name == 'length_l_mm'
                      and grid.row_param_name == ('width_b_mm' if key == 'card02' else 'diameter_d_mm'))
        actual_headers = raw[:ref['header_rows']]
        notes_text = normalize(' '.join(notes))
        result = dict(file=path.name, seconds=round(seconds, 3), correct=correct, total=total,
                      raw_headers=actual_headers, expected_headers=ref['values'][:ref['header_rows']],
                      title_present=normalize(context_ref[key]['title']) in normalize(' '.join(headers)),
                      note_text_matches=[normalize(n) in notes_text for n in context_ref[key]['notes']],
                      local_headers=headers, local_notes=notes, axes_match=axes_match,
                      document=doc.model_dump(mode='json'))
        results.append(result)
        print(f'{path.name}: {correct}/{total}, axes={axes_match}, notes={result["note_text_matches"]}, {seconds:.3f}s', flush=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--input', type=Path)
    parser.add_argument('--pattern', default='*.jpg')
    args = parser.parse_args()
    logging.disable(logging.WARNING)
    audit(args.output, args.input, args.pattern)
