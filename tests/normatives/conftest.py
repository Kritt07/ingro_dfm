import json
import os
import platform
import subprocess
from dataclasses import asdict
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import pytest
import pymupdf

from normdoc2json.ocr import iter_ocr_pages
from normdoc2json.ocr_engine import TesseractEngine
from .support import ROOT, PAGES


def pytest_configure(config):
    config.addinivalue_line('markers', 'normatives_ocr: real OCR on the four-manual corpus (opt-in)')
    initialize_report()


def pytest_collection_modifyitems(config, items):
    if os.environ.get('INGRO_RUN_NORMATIVES_OCR') != '1':
        for item in items:
            if item.get_closest_marker('normatives_ocr'):
                item.add_marker(pytest.mark.skip(reason='Set INGRO_RUN_NORMATIVES_OCR=1 for live corpus OCR'))


@pytest.fixture(scope='session')
def live_extract(tmp_path_factory):
    # Explicit live run must fail, not silently skip, if OCR dependencies are absent.
    engine = TesseractEngine(lang='rus+eng')
    folder = tmp_path_factory.mktemp('normatives')
    cache = {}

    def extract(page_id):
        if page_id not in cache:
            import time
            spec = PAGES[page_id]
            target = folder / f'{page_id}.pdf'
            with pymupdf.open(ROOT / spec['pdf']) as src, pymupdf.open() as out:
                out.insert_pdf(src, from_page=spec['fixture_page']-1, to_page=spec['fixture_page']-1)
                out.save(target)
            start = time.perf_counter()
            pages = list(iter_ocr_pages(target, engine=engine))
            assert len(pages) == 1, f'{page_id}: lost page'
            cache[page_id] = pages[0], time.perf_counter()-start
            capture = os.environ.get('INGRO_NORMATIVES_CAPTURE')
            if capture:
                path = Path(capture) / f'{page_id}.json'
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_text(json.dumps(asdict(pages[0]),ensure_ascii=False),encoding='utf-8')
        return cache[page_id]
    return extract


def pytest_runtest_logreport(report):
    path = os.environ.get('INGRO_NORMATIVES_REPORT')
    if not path or ('tests/normatives/' not in report.nodeid.replace('\\','/')):
        return
    if report.when != 'call' and report.outcome not in ('failed','skipped'):
        return
    record = {'test': report.nodeid, 'phase': report.when, 'outcome': report.outcome,
              'duration_s': report.duration, 'properties': dict(report.user_properties)}
    if report.failed or report.skipped:
        record['detail'] = str(report.longrepr)[:12000]
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open('a', encoding='utf-8') as stream:
        stream.write(json.dumps(record, ensure_ascii=False) + '\n')


def initialize_report():
    path = os.environ.get('INGRO_NORMATIVES_REPORT')
    if path:
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text('', encoding='utf-8')
        head = subprocess.run(['git','rev-parse','HEAD'], capture_output=True, text=True).stdout.strip()
        meta = {'started_utc': datetime.now(timezone.utc).isoformat(), 'commit': head,
                'python': platform.python_version(), 'live_ocr': os.environ.get('INGRO_RUN_NORMATIVES_OCR') == '1',
                'omp_thread_limit': os.environ.get('OMP_THREAD_LIMIT'),
                'note': 'Per-test progress, not full-document accuracy. Runtime is informational.'}
        destination.with_suffix('.meta.json').write_text(json.dumps(meta, indent=2), encoding='utf-8')


def pytest_sessionfinish(session, exitstatus):
    path = os.environ.get('INGRO_NORMATIVES_REPORT')
    if path and Path(path).exists():
        records = [json.loads(line) for line in Path(path).read_text('utf-8').splitlines()]
        summary = {'exit_code': int(exitstatus), 'outcomes': dict(Counter(r['outcome'] for r in records)),
                   'failed': [r['test'] for r in records if r['outcome']=='failed']}
        Path(path).with_suffix('.summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
