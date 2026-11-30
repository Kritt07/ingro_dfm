"""Real OCR of the three clean bilevel TIFF pages, including merged intervals."""
import json
from pathlib import Path
from normdoc2json.ocr import ocr_document


def test_clean_tiff_axes_and_numbers():
    fixtures=Path(__file__).parent/'fixtures'
    refs=json.loads((fixtures/'phone_photos/expected.json').read_text(encoding='utf-8'))
    doc=ocr_document(fixtures/'clean_scans/cards_300dpi.tiff')
    assert len(doc.cards)==3
    for (key,ref),card in zip(refs.items(),doc.cards):
        grid=card.table_grid
        assert grid.values_matrix == [[None if v=='-' else float(v.replace(',','.')) for v in row[1:]]
                                     for row in ref['values'][ref['header_rows']:]]
        assert grid.rows_range == [float(row[0]) for row in ref['values'][ref['header_rows']:]]
        assert grid.row_param_name == ('width_b_mm' if key=='card02' else 'diameter_d_mm')
        assert grid.col_param_name == 'length_l_mm'
        assert grid.cols_range == (
            ['Открытый паз | L ≤ 20 мм','Открытый паз | 20 < L ≤ 40 мм',
             'Закрытый паз | L ≤ 20 мм','Закрытый паз | 20 < L ≤ 40 мм'] if key=='card02'
            else [10.,20.,30.,50.] if key=='card01' else [10.,20.,30.,40.,60.])
