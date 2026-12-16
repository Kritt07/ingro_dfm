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


def test_internal_headers_stay_with_their_table():
    tables = [OCRTable((0, y, 100, y + 100),
                      [['Фрезерование', 'Фрезерование'],
                       [f'Карта{number}', f'Карта{number}'],
                       ['Размер', 'Время'], ['1', '2'],
                       ['см. карту 99', None]], [], [],
                      [(1, 1, 1, 2), (2, 1, 2, 2)])
              for y, number in [(0, 26), (200, 22)]]
    page = OCRPage('cards.png', 1, tables)
    for table, number in zip(tables, [26, 22]):
        assert table_header_lines(page, table) == ['Фрезерование', f'Карта{number}']


def test_internal_title_reaches_final_card(monkeypatch):
    table = OCRTable((0, 0, 100, 100),
                     [['Карта26', 'Карта26'], ['Размер', 'Время, мин'],
                      ['1', '2'], ['2', '3']], [], [], [(1, 1, 1, 2)])
    page = OCRPage('card.png', 1, [table])
    monkeypatch.setattr('normdoc2json.ocr.iter_ocr_pages', lambda *a, **k: iter([page]))
    document = ocr_document('card.png')
    assert document.cards[0].card_id == 'CARD_CARD_26_P1_T1'
    assert document.cards[0].card_title == 'Карта26'


def test_reference_is_not_a_title():
    table = OCRTable((0, 0, 100, 100),
                     [['См. Карта 99', None], ['Размер', 'Время'], ['1', '2']], [], [])
    assert table_header_lines(OCRPage('card.png', 1, [table]), table) == []


@pytest.mark.parametrize('title', ['Поправочные коэффициенты',
                                   '__________ Фоправочные коэффициенты на время обработки'])
def test_coefficient_footer_keeps_its_values_outside_the_time_matrix(monkeypatch, title):
    rows = [['Диаметр', '10', '20'], ['20', '3,10', '3,20'],
            [title] * 3, ['Твердость', 'до 220', 'свыше 220'],
            ['Коэффициент', '1,0', '1,2']]
    table = OCRTable((0, 0, 100, 100), rows, [], [], [(3, 1, 3, 3)])
    monkeypatch.setattr('normdoc2json.ocr.iter_ocr_pages',
                        lambda *args, **kwargs: [OCRPage('card.png', 1, [table])])
    document = ocr_document('card.png')
    assert document.cards[0].table_grid.values_matrix == [[3.1, 3.2]]
    assert document.source_metadata.requires_manual_review
    assert any('свыше 220' in w and '1,2' in w for w in document.source_metadata.warnings)


def test_json_word_line_is_accepted():
    from normdoc2json.ocr_engine import OCRWord
    from normdoc2json.table_context import ocr_text_lines

    words = [OCRWord('Карта', [0, 0, 40, 10], .99, [1, 1, 1]),
             OCRWord('26', [45, 0, 60, 10], .99, [1, 1, 1])]
    assert [line.text for line in ocr_text_lines(words)] == ['Карта 26']


def test_trailing_column_indices_are_retained_outside_numeric_rows(monkeypatch):
    rows = [['Размер', '10', '20', '30'], ['52', '1', '0,85', '1,1'],
            ['Индекс', 'Индекс', 'а', 'б']]
    table = OCRTable((0, 0, 100, 100), rows, [], [], [(3, 1, 3, 2)])
    monkeypatch.setattr('normdoc2json.ocr.iter_ocr_pages',
                        lambda *args, **kwargs: [OCRPage('card.png', 1, [table])])
    document = ocr_document('card.png')
    assert document.cards[0].table_grid.values_matrix == [[1, .85, 1.1]]
    assert any('column index row' in w and '"а", "б"' in w for w in document.source_metadata.warnings)


def test_header_in_open_border_above_cells():
    from normdoc2json.ocr_engine import OCRWord
    table = OCRTable((0, 0, 200, 200), [['Размер', 'Время'], ['1', '2']],
                     [[(0, 80, 100, 100), (100, 80, 200, 100)],
                      [(0, 100, 100, 200), (100, 100, 200, 200)]], [])
    words = [OCRWord('КАРТА 16', (100, 20, 180, 30), .99, (1, 1, 1)),
             OCRWord('Диаметр прутка 26–40 мм', (10, 40, 190, 50), .99, (1, 1, 2)),
             OCRWord('см. карту 99', (10, 120, 90, 130), .99, (1, 1, 3))]
    page = OCRPage('card.png', 1, [table], words)
    assert table_header_lines(page, table) == ['КАРТА 16', 'Диаметр прутка 26–40 мм']


def test_conditions_below_internal_card_number():
    table = OCRTable((0, 0, 100, 100),
                     [['Карта17', None], ['Для стали', None],
                      ['Размер', 'Время'], ['1', '2']], [], [])
    assert table_header_lines(OCRPage('card.png', 1, [table]), table) == ['Карта17', 'Для стали']


def test_real_open_border_header_reaches_parser():
    from norm_importer.header_parser import parse_card_header
    page = observed_page('b1_p0151_header')
    header = parse_card_header(table_header_lines(page, page.tables[0]))
    # Manually checked against page 151; the stored OCR is only input evidence.
    assert header.card_id == 'DOC_CARD_16'


def test_split_numeric_body_uses_only_its_retained_header(monkeypatch):
    page = observed_page('b1_p0151_header')
    header = page.tables[0]
    body = OCRTable((91, 1283, 1804, 2618), [['59', '63'], ['62', '66']], [], [],
                    body_only=True, header_bbox=tuple(header.bbox))
    other = OCRTable((2000, 215, 2600, 1283), [['Карта 17', None]], [], [])
    page.tables.extend([other, body])
    assert 'Карта 17' not in table_header_lines(page, body)
    monkeypatch.setattr('normdoc2json.ocr.iter_ocr_pages', lambda *args, **kwargs: [page])
    document = ocr_document('scan.png')
    card, = [c for c in document.cards if c.table_grid.values_matrix == [[59, 63], [62, 66]]]
    assert '_CARD_16_' in card.card_id
    failures = [w for w in document.source_metadata.warnings if 'semantic conversion failed' in w]
    # The unrelated one-row table is malformed; the linked header is context.
    assert len(document.cards) == 1
    assert len(failures) == 1 and 'table 2:' in failures[0]
    body.header_bbox = None
    assert not any('16' in line for line in table_header_lines(page, body))


def test_damaged_split_body_still_reports_conversion_failure(monkeypatch):
    page = observed_page('b1_p0151_header')
    body = OCRTable((91, 1283, 1804, 2618), [['59', '63'], ['62']], [], [],
                    body_only=True, header_bbox=tuple(page.tables[0].bbox))
    page.tables.append(body)
    monkeypatch.setattr('normdoc2json.ocr.iter_ocr_pages', lambda *args, **kwargs: [page])
    with pytest.raises(ValueError, match='table 2: semantic conversion failed'):
        ocr_document('scan.png')
