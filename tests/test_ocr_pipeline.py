import numpy as np
from PIL import Image
from normdoc2json.ocr import iter_ocr_pages


def test_no_empty_cards_or_isolated_drawing_dimensions(monkeypatch):
    import pytest
    from normdoc2json.ocr import OCRPage, ocr_document
    from normdoc2json.ocr_tables import OCRTable

    grid = OCRTable((0,0,100,100), [['N','tool','a','b','c'], [']','18 6','380','75','1,33'],
                                     ['2','21 8','300','75','1,33']], [], [])
    empty = OCRTable((0,110,100,160), [['x','y'],['1','?']], [], [])
    drawing = OCRTable((0,170,100,250), [['?', 'x', '>', '|'], ['7', '?', 'a', 'b'],
                                          ['x', 'y', 'z', '2'], ['?', '<', '>', 'u']], [], [], body_only=True)
    page = OCRPage('scan.png', 1, [grid, empty, drawing])
    monkeypatch.setattr('normdoc2json.ocr.iter_ocr_pages', lambda *a, **k: [page])
    doc = ocr_document('scan.png')
    card, = doc.cards
    assert card.table_grid.values_matrix[0] == [None, 380, 75, 1.33]
    assert card.table_grid.rows_range[0] == 'row_1'
    assert doc.source_metadata.requires_manual_review
    for reason in ('damaged row label', 'no numeric body', 'possible drawing'):
        assert any(reason in w for w in doc.source_metadata.warnings)
    page.tables[:] = [empty]
    with pytest.raises(ValueError, match='No valid cards extracted'):
        ocr_document('scan.png')


def test_tiff_continues_after_engine_failure(tmp_path):
    frames=[Image.fromarray(np.full((100,100,3),255,np.uint8)) for _ in range(2)]
    path=tmp_path/'pages.tiff'
    frames[0].save(path,save_all=True,append_images=frames[1:],dpi=(300,300))
    class Engine:
        calls=0
        def recognize(self,image):
            self.calls+=1
            if self.calls==1: raise RuntimeError('test failure')
            return []
    pages=list(iter_ocr_pages(path,engine=Engine()))
    assert [p.page_number for p in pages]==[1,2]
    assert any('test failure' in w for w in pages[0].warnings)
    assert any('No closed table' in w for w in pages[1].warnings)


def test_pdf_pixel_limit(tmp_path):
    import pymupdf
    doc=pymupdf.open(); doc.new_page()
    path=tmp_path/'large.pdf';doc.save(path);doc.close()
    pages=list(iter_ocr_pages(path,engine=object(),max_pixels=100))
    assert pages[0].requires_manual_review
    assert 'pixel limit' in pages[0].warnings[0]


def test_bad_cell_keeps_card_and_raw_evidence(monkeypatch):
    from normdoc2json.ocr import OCRPage, ocr_document
    from normdoc2json.ocr_tables import OCRTable
    table=OCRTable((0,0,100,100),[['D','10','20'],['5','0,28','?']],[],[])
    monkeypatch.setattr('normdoc2json.ocr.iter_ocr_pages',lambda *a,**k:iter([OCRPage('test.png',1,[table])]))
    document=ocr_document('test.png')
    assert document.cards[0].table_grid.values_matrix==[[.28,None]]
    assert table.values[1][2]=='?'
    assert document.source_metadata.requires_manual_review
    assert any("R2C3" in w and "'?'" in w for w in document.source_metadata.warnings)


def test_recovered_body_retains_first_row_and_column(monkeypatch):
    from normdoc2json.ocr import OCRPage, ocr_document
    from normdoc2json.ocr_tables import OCRTable

    table = OCRTable((0, 0, 100, 100), [['3,6', '4,6'], ['4,5', '?']], [], [], body_only=True)
    page = OCRPage('scan.png', 1, [table])
    monkeypatch.setattr('normdoc2json.ocr.iter_ocr_pages', lambda *args, **kwargs: [page])
    document = ocr_document('scan.png')
    grid = document.cards[0].table_grid
    assert grid.values_matrix == [[3.6, 4.6], [4.5, None]]
    assert grid.rows_range == ['row_1', 'row_2']
    assert grid.cols_range == ['col_1', 'col_2']
    assert document.source_metadata.requires_manual_review
    assert any('without verified axes' in w for w in document.source_metadata.warnings)


def test_detached_border_before_decimal_requires_review(monkeypatch):
    from normdoc2json.ocr import OCRPage, ocr_document
    from normdoc2json.ocr_tables import OCRTable

    table = OCRTable((0, 0, 100, 100), [['D', '10', '20'], ['42', '| 4,00', '1| 2,00']], [], [])
    page = OCRPage('scan.png', 1, [table])
    monkeypatch.setattr('normdoc2json.ocr.iter_ocr_pages', lambda *args, **kwargs: [page])
    doc = ocr_document('scan.png')
    assert doc.cards[0].table_grid.values_matrix == [[4.0, None]]
    assert any('R2C2' in w and '| 4,00' in w for w in doc.source_metadata.warnings)
    assert doc.source_metadata.requires_manual_review
