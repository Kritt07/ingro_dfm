"""Reproducible integration corpus; synthetic sources are not acceptance originals."""
import argparse
import json
import shutil
from pathlib import Path

from docx import Document
from openpyxl import Workbook
import pymupdf

from tests.test_ocr_real import sample

FIXTURES = Path(__file__).parent / 'fixtures'
MATRIX = [[.28, 0], [.45, .88]]


def prepare_corpus(folder: Path):
    folder.mkdir(parents=True, exist_ok=True)
    entries = []
    def record(name, matrix=MATRIX, pages=1, origin='synthetic'):
        entries.append(dict(file=name, values_matrix=matrix, pages=pages, origin=origin))

    for name in ('ruled', 'borderless'):
        shutil.copyfile(FIXTURES / 'pdf_tables' / f'{name}.pdf', folder / f'{name}.pdf')
        record(f'{name}.pdf', [[.28, None], [0, .88]])
    rows = [['Диаметр D, мм', 'Длина L, мм', ''], ['', '10', '20'],
            ['5', '0,28', '0'], ['10', '0,45', '0,88']]
    for number in (1, 2):
        title = f'Карта {number:02}. Сверление отверстий'
        note = 'При сверлении глухих отверстий табличное время умножать на 1,2.'
        doc = Document()
        doc.add_paragraph(title)
        table = doc.add_table(rows=4, cols=3)
        for r, row in enumerate(rows):
            for c, value in enumerate(row):
                table.cell(r, c).text = value
        table.cell(0, 0).merge(table.cell(1, 0))
        table.cell(0, 1).merge(table.cell(0, 2))
        doc.add_paragraph('Примечания:')
        doc.add_paragraph(note)
        doc.save(folder / f'word{number}.docx')
        record(f'word{number}.docx')
        book = Workbook()
        sheet = book.active
        sheet.title = title
        sheet.append([title])
        for row in rows:
            sheet.append(row)
        sheet.merge_cells('A2:A3')
        sheet.merge_cells('B2:C2')
        sheet.append(['Примечания: ' + note])
        book.save(folder / f'excel{number}.xlsx')
        book.close()
        record(f'excel{number}.xlsx')
    image = sample()
    image.save(folder / 'screenshot.png', dpi=(300, 300))
    record('screenshot.png')
    image.save(folder / 'multipage.tiff', save_all=True, append_images=[image], dpi=(300, 300))
    record('multipage.tiff', pages=2)
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=240, height=168)
        page.insert_image(page.rect, filename=str(folder / 'screenshot.png'))
        pdf.save(folder / 'scan.pdf')
        record('scan.pdf')
        page = pdf.new_page(width=240, height=168)
        page.insert_image(page.rect, filename=str(folder / 'screenshot.png'))
        page.insert_text((10, 165), 'hybrid page', fontsize=4)
        pdf.save(folder / 'hybrid.pdf')
        record('hybrid.pdf', pages=2)
    photo = 'card01_straight.jpg'
    shutil.copyfile(FIXTURES / 'phone_photos' / photo, folder / photo)
    ref = json.loads((FIXTURES / 'phone_photos/expected.json').read_text(encoding='utf-8'))['card01']
    matrix = [[float(v.replace(',', '.')) if v != '-' else None for v in row[1:]]
              for row in ref['values'][ref['header_rows']:]]
    record(photo, matrix, origin='existing phone photograph')
    (folder / 'manifest.json').write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding='utf-8')
    return entries


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(prepare_corpus(args.output), ensure_ascii=False, indent=2))
