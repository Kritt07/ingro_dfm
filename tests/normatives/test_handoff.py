"""Fast failures at the extraction/semantics boundary, independent of OCR models."""
import re

import pytest

from normdoc2json.ocr import OCRPage, ocr_document, table_header_lines
from normdoc2json.ocr_tables import OCRTable
from .support import observed_page


@pytest.mark.parametrize('page_id,card', [('b4_p0046',10),('b4_p0074',22)])
def test_title_inside_table_reaches_header_parser(page_id, card):
    # Historical OCR already read these titles correctly. This checks current
    # handoff code, not whether the historical OCR happened to be successful.
    page = observed_page(page_id)
    assert any(re.search(rf'Карта\s*{card}\b', str(cell), re.I)
               for t in page.tables for row in t.values for cell in row)
    titles = ' '.join(line for t in page.tables for line in table_header_lines(page,t))
    assert re.search(rf'Карта\s*{card}\b', titles, re.I), f'{page_id}: title lost at handoff: {titles!r}'


def test_power_group_header_is_not_restored_into_numeric_values(monkeypatch):
    # Minimal, manually transcribed projection of book 4, PDF page 46, card 10:
    # positions 1 and 7, left regime group. This is NOT a full-table golden grid.
    first = 'Для станков мощностью 4,8 кВт'
    second = 'Для станков мощностью 7,5-10 кВт'
    values = [['№ позиции','n, об/мин','Sм, мм/мин','V, м/мин','t100, мин'],
              [first]*5, ['1','190','96','48','1,04'],
              [second]*5, ['7','150','190','38','0,52']]
    table = OCRTable((0,0,500,500),values,[],[],[(2,1,2,5),(4,1,4,5)])
    page = OCRPage('card10.png',46,[table])
    monkeypatch.setattr('normdoc2json.ocr.iter_ocr_pages', lambda *a, **k: iter([page]))
    document = ocr_document('card10.png')
    rows = [row for card in document.cards for row in card.table_grid.values_matrix]
    assert [190.,96.,48.,1.04] in rows
    assert [150.,190.,38.,.52] in rows
    assert not any('semantic conversion failed' in w for w in document.source_metadata.warnings)
