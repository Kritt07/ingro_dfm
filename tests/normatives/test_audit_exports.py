"""Source-based checks for drawings, reference pages and real numeric tables."""
import logging

import pymupdf
import pytest

from norm_importer.cli import process_single_file
from .support import PAGES, ROOT, GOLDEN
from .test_export import validate_export

pytestmark = pytest.mark.normatives_ocr


def convert(page_id, folder):
    spec = PAGES[page_id]
    source = folder / 'input.pdf'
    index = spec['fixture_page'] - 1
    with pymupdf.open(ROOT / spec['pdf']) as book, pymupdf.open() as page:
        page.insert_pdf(book, from_page=index, to_page=index)
        page.save(source)
    return process_single_file(source, 'rus+eng', False, logging.getLogger(__name__))


@pytest.mark.parametrize('page_id,reason', [
    ('b1_p0031', 'captioned figure'),
    ('b1_p0049', 'captioned figure'),
    ('b2_p0020', 'captioned figure'),
    ('b4_p0019', 'captioned figure'),
    ('b2_p0249', 'no numeric body found'),
    ('b4_p0016', 'textual body without numeric norms'),
    ('b4_p0178', 'textual body without numeric norms'),
])
def test_reference_page_does_not_create_numeric_card(tmp_path, page_id, reason):
    with pytest.raises(ValueError, match='^No valid cards extracted:') as exc:
        convert(page_id, tmp_path)
    message = str(exc.value)
    assert reason in message
    assert 'semantic conversion failed' not in message
    assert 'OCR failed' not in message


@pytest.mark.parametrize('page_id', ['b1_p0078', 'b1_p0166', 'b4_p0074'])
def test_table_survives_adjacent_artwork_and_damaged_labels(tmp_path, page_id):
    doc = convert(page_id, tmp_path)
    card, = doc.cards
    assert doc.source_metadata.requires_manual_review
    output = tmp_path / 'output.json'
    doc.to_json_file(str(output))
    metrics, errors = validate_export(output, GOLDEN['pages'].get(page_id, {}))
    assert not errors
    matrix = card.table_grid.values_matrix
    if page_id == 'b4_p0074':
        assert len(matrix) == 8
        assert metrics['numeric_correct'] == 24
        assert matrix[0][-8:] == [380, 75, 21, 1.33, 480, 60, 27, 1.66]
        assert any('column index row' in w for w in doc.source_metadata.warnings)
    elif page_id == 'b1_p0166':
        assert len(matrix) == 9
        assert '_CARD_21_' in card.card_id
    else:
        assert matrix[0][-3:] == [[12, 25], [6, 12], [2, 5]]
