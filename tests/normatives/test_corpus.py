import hashlib
import json
import math
from collections import Counter

import pymupdf
import pytest

from normdoc2json.ocr_tables import OCRTable
from .support import ROOT, MANIFEST, GOLDEN, PAGES, numeric_score, geometry_errors


def test_sampling_is_twenty_percent_per_book_and_contains_known_failures():
    population = json.loads((ROOT / 'population.json').read_text('utf-8'))
    ids = {c['id'] for c in population}
    assert len(ids) == len(population) == 726
    cases = MANIFEST['cases']
    assert len({c['id'] for c in cases}) == len(cases) == 149
    sampled = [c for c in cases if c['selection'] == 'sample']
    counts = Counter(c['book'] for c in sampled)
    assert set(counts) == {1,2,3,4}
    assert sum(counts.values()) == 147
    assert all(c['id'] in ids for c in sampled)
    for book in MANIFEST['books']:
        total = sum(c['book'] == book['book'] for c in population)
        assert total == book['population']
        assert counts[book['book']] == book['sample'] == math.ceil(total * .2)
    assert {'b1_p0151','b2_p0077',*GOLDEN['pages']} <= set(PAGES)
    assert all(c['id'] in {s for p in PAGES.values() for s in p['sample_ids']} for c in cases)


@pytest.mark.parametrize('book', MANIFEST['books'], ids=lambda b: f"book{b['book']}")
def test_bundled_sources_are_intact_and_page_mapping_is_complete(book):
    path = ROOT / book['fixture_pdf']
    assert hashlib.sha256(path.read_bytes()).hexdigest() == book['fixture_sha256']
    records = [p for p in PAGES.values() if p['book'] == book['book']]
    with pymupdf.open(path) as pdf:
        assert len(pdf) == len(records) == book['fixture_pages']
        assert sorted(p['fixture_page'] for p in records) == list(range(1,len(pdf)+1))
        for p in records:
            assert 1 <= p['source_page'] <= book['source_pages']
            assert p['source_page'] in book['observed_page_numbers']
            assert pdf[p['fixture_page']-1].get_images(), p['id']


def test_numeric_oracle_counts_missing_rows_and_does_not_reuse_or_reorder_cells():
    def table(rows):
        return OCRTable((0,0,10,10), rows, [], [])
    assert numeric_score([], [[1,2],[3,4]]) == (0,4)
    assert numeric_score([table([['1','2']])], [[1,2],[1,2]]) == (2,4)
    assert numeric_score([table([['2','1']])], [[1,2]]) == (0,2)
    assert numeric_score([table([['label','1,2','3.4']])], [[1.2,3.4]]) == (2,2)
    assert numeric_score([table([['1-2','3']])], [[1,2,3]]) == (0,3)


def test_geometry_oracle_accepts_valid_merge_and_rejects_conflicting_or_overlapping_spans():
    good = OCRTable((0,0,20,20), [['title','title'],['1','2']],
                    [[(0,0,20,10)]*2,[(0,10,10,20),(10,10,20,20)]], [], [(1,1,1,2)])
    assert not geometry_errors([good])
    good.values[0][1] = 'other title'
    assert any('inconsistent merge' in e for e in geometry_errors([good]))
    good.merged_ranges.append((1,2,2,2))
    assert any('overlapping merges' in e for e in geometry_errors([good]))


def test_geometry_oracle_tolerates_shared_border_pixels():
    table = OCRTable((0,0,200,100), [['a','b'],['1','2']],
                     [[(0,0,102,50),(99,0,200,50)],[(0,49,102,100),(99,49,200,100)]], [])
    assert not geometry_errors([table])


def test_progress_distinguishes_fixes_regressions_and_missing_tests():
    from .progress import compare
    before = {k:{'outcome':v} for k,v in [('fix','failed'),('break','passed'),('skip','passed'),('gone','failed')]}
    after = {k:{'outcome':v} for k,v in [('fix','passed'),('break','failed'),('skip','skipped'),('new','passed')]}
    assert compare(after,before) == {'fixed':['fix'],'regressed':['break'],'no_longer_executed':['skip'],
                                     'added':['new'],'missing':['gone']}
