"""Opt-in full live OCR. Run with INGRO_RUN_NORMATIVES_OCR=1.

147 sampled candidates + two missed pages, 139 unique page extractions cached
within this run only. No cached historical OCR can satisfy these assertions.
"""
import re

import pytest

from normdoc2json.ocr import table_header_lines
from .support import MANIFEST, GOLDEN, geometry_errors, manual_errors, numeric_score

pytestmark = pytest.mark.normatives_ocr


@pytest.mark.parametrize('case', MANIFEST['cases'], ids=lambda c: c['id'])
def test_live_manual_sample(case, live_extract, record_property):
    page_id = f"b{case['book']}_p{case['source_page']:04d}"
    page, elapsed = live_extract(page_id)
    errors = []
    if not page.tables:
        errors.append('table_detection: no table found on sampled source page')
    errors += ['grid_geometry: '+e for e in geometry_errors(page.tables)]
    errors += manual_errors(page_id, page.tables, page.image_shape)
    if any('failed:' in w.lower() for w in page.warnings):
        errors.append('ocr_runtime: page/table OCR failure')
    expected = GOLDEN['pages'].get(page_id,{})
    metrics = {'page': page_id, 'book': case['book'], 'source_page': case['source_page'],
               'tables': len(page.tables), 'warning_count': len(page.warnings),
               'elapsed_s': round(elapsed,3), 'numeric_correct': None, 'numeric_total': None}
    if expected.get('numeric_rows'):
        correct,total = numeric_score(page.tables,expected['numeric_rows'])
        metrics.update(numeric_correct=correct,numeric_total=total)
        if correct/total < GOLDEN['numeric_threshold']:
            errors.append(f'numeric_ocr: {correct}/{total} below 85% of manually checked cells')
    if 'card_number' in expected:
        title = ' '.join(line for t in page.tables for line in table_header_lines(page,t))
        if not re.search(rf"Карта\s*{expected['card_number']}\b", title, re.I):
            errors.append(f"header_handoff: card {expected['card_number']} not passed to parser")
    metrics['error_categories'] = sorted({e.split(':')[0] for e in errors})
    record_property('metrics',metrics)
    assert not errors, f"{case['id']}: " + '; '.join(errors[:15])
