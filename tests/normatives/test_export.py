"""Real PDF -> CLI -> disk JSON checks; no historical OCR replay."""
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pymupdf
import pytest

from norm_importer.schema import NormDocDocument
from .support import GOLDEN, PAGES, ROOT, numeric_score


def validate_export(path, expected):
    raw = path.read_bytes()
    assert not raw.startswith(b'\xef\xbb\xbf'), 'JSON contains UTF-8 BOM'
    data = json.loads(raw.decode('utf-8'))
    assert set(data) == {'schema_version', 'source_metadata', 'cards'}
    document = NormDocDocument.model_validate(data)
    ids = [card.card_id for card in document.cards]
    errors = []
    for card in document.cards:
        if not any(value is not None for row in card.table_grid.values_matrix for value in row):
            errors.append(f'empty numeric matrix: {card.card_id}')
    if len(ids) != len(set(ids)):
        errors.append('duplicate card_id')
    warnings = document.source_metadata.warnings
    if warnings and not document.source_metadata.requires_manual_review:
        errors.append('warnings without requires_manual_review')
    if any('semantic conversion failed' in w.lower() for w in warnings):
        errors.append('one or more tables lost during semantic conversion')
    candidates = document.cards
    if 'card_number' in expected:
        number = str(expected['card_number'])
        candidates = [c for c in candidates
                      if re.search(rf'_CARD_0*{number}(?:_|$)', c.card_id)
                      and re.search(rf'Карта\s*(?:№\s*)?0*{number}\b', c.card_title, re.I)]
        if not candidates:
            errors.append(f'expected card {number} missing from final JSON')
    metrics = {'cards': len(document.cards), 'warning_count': len(warnings),
               'requires_manual_review': document.source_metadata.requires_manual_review,
               'numeric_correct': None, 'numeric_total': None,
               'content_coverage': 'manual fragment' if expected.get('numeric_rows') else 'schema only'}
    if expected.get('numeric_rows'):
        # Match within one final card, never concatenate unrelated cards.
        scores = [numeric_score([SimpleNamespace(values=c.table_grid.values_matrix)],
                                expected['numeric_rows']) for c in candidates]
        total = sum(len(row) for row in expected['numeric_rows'])
        correct = max((score[0] for score in scores), default=0)
        metrics.update(numeric_correct=correct, numeric_total=total)
        if correct / total < GOLDEN['numeric_threshold']:
            errors.append(f'final numeric matrix: {correct}/{total} below threshold')
    return metrics, errors


@pytest.fixture(scope='session')
def export_folder():
    base = Path(os.environ.get('INGRO_EXPORT_DIR', 'reports/normatives/export-runs'))
    folder = base / datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    folder.mkdir(parents=True, exist_ok=False)
    yield folder
    records_path = folder / 'results.jsonl'
    records = [json.loads(line) for line in records_path.read_text('utf-8').splitlines()] if records_path.exists() else []
    summary = {'pages_checked': len(records), 'passed': sum(r['passed'] for r in records),
               'failed': [r['page'] for r in records if not r['passed']],
               'conversion_s': round(sum(r['conversion_s'] or 0 for r in records), 3),
               'validation_s': round(sum(r['validation_s'] or 0 for r in records), 3),
               'note': 'Per-page CLI runs include process startup. Schema success is not full semantic accuracy.'}
    (folder / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')


@pytest.mark.normatives_ocr
@pytest.mark.parametrize('page_id', sorted(PAGES))
def test_pdf_to_saved_json(page_id, export_folder, record_property):
    spec = PAGES[page_id]
    folder = export_folder / page_id
    folder.mkdir()
    source, output = folder / 'input.pdf', folder / 'output.json'
    with pymupdf.open(ROOT / spec['pdf']) as src, pymupdf.open() as out:
        index = spec['fixture_page'] - 1
        assert 0 <= index < len(src), 'fixture page out of bounds'
        out.insert_pdf(src, from_page=index, to_page=index)
        out.save(source)
    metrics = {'page': page_id, 'source_pdf': spec['pdf'],
               'source_page': spec['source_page'], 'output': str(output),
               'conversion_s': None, 'validation_s': None}
    started = time.perf_counter()
    try:
        with (folder / 'cli.log').open('w', encoding='utf-8') as log:
            try:
                result = subprocess.run(
                    [sys.executable, '-m', 'norm_importer.cli', '--input', str(source),
                     '--output', str(output), '--strict'],
                    stdout=log, stderr=subprocess.STDOUT, timeout=600,
                    env={**os.environ, 'PYTHONIOENCODING': 'utf-8'})
            finally:
                metrics['conversion_s'] = round(time.perf_counter() - started, 3)
        metrics['exit_code'] = result.returncode
        assert output.is_file(), f'No output JSON; see {folder / "cli.log"}'
        started = time.perf_counter()
        try:
            details, errors = validate_export(output, GOLDEN['pages'].get(page_id, {}))
            metrics.update(details)
            expected_exit = 1 if details['requires_manual_review'] or details['warning_count'] else 0
            if result.returncode != expected_exit:
                errors.append(f'unexpected CLI exit code {result.returncode}')
            assert not errors, '; '.join(errors)
        finally:
            metrics['validation_s'] = round(time.perf_counter() - started, 3)
    except Exception as exc:
        metrics['error'] = str(exc)
        raise
    finally:
        metrics['passed'] = 'error' not in metrics
        (folder / 'metrics.json').write_text(
            json.dumps(metrics, ensure_ascii=False, indent=2), encoding='utf-8')
        with (export_folder / 'results.jsonl').open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(metrics, ensure_ascii=False) + '\n')
        record_property('metrics', metrics)
