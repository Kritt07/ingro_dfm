"""Independent checks. Historical OCR shapes/values are never expected answers."""
import json
import re
from pathlib import Path

from normdoc2json.ocr import OCRPage
from normdoc2json.ocr_engine import OCRWord
from normdoc2json.ocr_tables import OCRTable

ROOT = Path(__file__).parents[1] / 'fixtures' / 'normatives'
MANIFEST = json.loads((ROOT / 'manifest.json').read_text('utf-8'))
GOLDEN = json.loads((ROOT / 'golden.json').read_text('utf-8'))
PAGES = {p['id']: p for p in MANIFEST['pages']}
# All 31 E01 pages from NORMATIVES_RUN_ERRORS.md, including overlaps with OCR
# and detection failures. These are inputs, never expected geometry snapshots.
CONFLICT_PAGES = [f'b{book}_p{page:04d}' for book, pages in {
    1: [31,47,49,78,112],
    2: [10,18,20,77,93,103,127,163,173,196,207],
    4: [19,23,28,49,63,69,74,80,93,97,103,105,108,128,131],
}.items() for page in pages]


def observed_page(page_id):
    data = json.loads((ROOT / 'observed' / f'{page_id}.json').read_text('utf-8'))
    data['tables'] = [OCRTable(**t) for t in data['tables']]
    data['blocks'] = [OCRWord(**w) for w in data['blocks']]
    return OCRPage(**data)


def intersection(a, b):
    return max(0, min(a[2], b[2])-max(a[0], b[0])) * max(0, min(a[3], b[3])-max(a[1], b[1]))


def area(box):
    return max(0, box[2]-box[0]) * max(0, box[3]-box[1])


def geometry_errors(tables):
    errors = []
    for ti, table in enumerate(tables, 1):
        rows = len(table.values)
        cols = len(table.values[0]) if rows else 0
        if rows < 2 or cols < 2 or any(len(r) != cols for r in table.values):
            errors.append(f'T{ti}: malformed/empty grid')
            continue
        occupied = set()
        for r0,c0,r1,c1 in table.merged_ranges:
            if not (1 <= r0 <= r1 <= rows and 1 <= c0 <= c1 <= cols):
                errors.append(f'T{ti}: out-of-bounds merge {(r0,c0,r1,c1)}')
                continue
            cells = {(r,c) for r in range(r0-1,r1) for c in range(c0-1,c1)}
            if occupied & cells:
                errors.append(f'T{ti}: overlapping merges {(r0,c0,r1,c1)}')
            occupied |= cells
            texts = {str(table.values[r][c]).strip() for r,c in cells if table.values[r][c]}
            boxes = {tuple(table.cell_bboxes[r][c]) for r,c in cells if table.cell_bboxes[r][c]}
            if len(texts) > 1 or len(boxes) > 1:
                errors.append(f'T{ti}: inconsistent merge {(r0,c0,r1,c1)}')
        boxes = sorted({tuple(b) for row in table.cell_bboxes for b in row if b})
        for i, a in enumerate(boxes):
            for b in boxes[i+1:]:
                # Axis-aligned boxes around slanted contours can share a narrow
                # border band. Check substantial overlap, not 1-4 pixel padding.
                dx = min(a[2],b[2])-max(a[0],b[0])
                dy = min(a[3],b[3])-max(a[1],b[1])
                if min(dx,dy) > 6 and intersection(a,b) > .20 * min(area(a),area(b)):
                    errors.append(f'T{ti}: overlapping cell rectangles {a} / {b}')
                    break
    return errors


def scalar(value):
    if value is None:
        return None
    text = str(value).strip().replace(',', '.')
    return float(text) if re.fullmatch(r'[+-]?\d+(?:\.\d+)?', text) else None


def numeric_score(tables, expected_rows):
    """Best ordered one-to-one row alignment, contiguous columns; no token bag.

    Missing rows count as zero. Each actual row can contribute once. No production
    number parser is used: a parser regression must not alter the oracle.
    """
    actual = [[scalar(v) for v in row] for t in tables for row in t.values]
    previous = [0] * (len(actual)+1)
    for expected in expected_rows:
        current = [0] * (len(actual)+1)
        for j, row in enumerate(actual, 1):
            score = max((sum(a == e for a,e in zip(row[start:],expected))
                         for start in range(max(1,len(row)-len(expected)+1))), default=0)
            current[j] = max(current[j-1], previous[j], previous[j-1]+score)
        previous = current
    return previous[-1], sum(map(len,expected_rows))


def manual_errors(page_id, tables, shape=None):
    expected = GOLDEN['pages'].get(page_id, {})
    errors = []
    if expected and not any(len(t.values) >= expected['minimum_rows'] and
                            len(t.values[0]) >= expected['minimum_cols'] for t in tables):
        errors.append('table_detection: real body missing/truncated (manual lower bound)')
    if shape and 'forbidden_region' in expected:
        height,width = shape
        x0,y0,x1,y1 = expected['forbidden_region']
        drawing = (x0*width,y0*height,x1*width,y1*height)
        if any(intersection(t.bbox,drawing) / max(1,area(t.bbox)) > .8 for t in tables):
            errors.append('false_positive: drawing classified as table')
    return errors
