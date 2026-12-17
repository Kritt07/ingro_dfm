"""Render the three photographed teaching cards as clean 300-DPI raster pages.

Values come from manually transcribed fixtures, never from OCR output.
These are synthetic scan equivalents, not physical scanner captures.
"""
import argparse
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

REFERENCES = Path(__file__).parent / 'fixtures/phone_photos'
CONDITIONS = {
    'card01': 'Условия применимости — сталь 45, сверло Р6М5, сквозное отверстие. '
              'Табличное время Ttbl дано в минутах. Значения D и L задают верхние границы интервалов включительно.',
    'card02': 'Условия применимости — алюминиевый сплав, концевая фреза, глубина паза до 5 мм. '
              'В таблице приведено Ttbl, мин. Ширина B задаёт верхнюю границу интервала включительно.',
    'card03': 'Условия применимости — серый чугун, расточной резец, единичное производство. '
              'Шероховатость Ra 3,2; квалитет IT9. Диаметр ØD и длина L заданы в мм. '
              'Все значения времени указаны в минутах.',
}


def generate(output, font_path):
    output.mkdir(parents=True, exist_ok=True)
    tables = json.loads((REFERENCES / 'expected.json').read_text(encoding='utf-8'))
    contexts = json.loads((REFERENCES / 'expected_context.json').read_text(encoding='utf-8'))
    body = ImageFont.truetype(str(font_path), 42)
    title = ImageFont.truetype(str(font_path), 68)
    small = ImageFont.truetype(str(font_path), 34)
    pages = []
    manifest = []
    for key, reference in tables.items():
        image = Image.new('L', (2480, 3508), 255)
        draw = ImageDraw.Draw(image)
        def paragraph(text, y, font=body, width=2140):
            line = ''
            for word in text.split():
                candidate = (line + ' ' + word).strip()
                if draw.textlength(candidate, font=font) > width and line:
                    draw.text((170, y), line, font=font, fill=0)
                    y += 62
                    line = word
                else:
                    line = candidate
            draw.text((170, y), line, font=font, fill=0)
            return y + 62
        paragraph('NormDoc2JSON · Тест распознавания', 150, small)
        paragraph(contexts[key]['title'], 240, title)
        paragraph('Учебные значения для проверки OCR. Для производственных расчётов не применять.', 365, small)
        y = paragraph(CONDITIONS[key], 490) + 90
        if key == 'card03':
            y = paragraph('Расчётная формула', y)
            y = paragraph('T = (Ttbl + Tvid) × Кгл × Кж', y) + 55
        values = reference['values']
        cols, rows = len(values[0]), len(values)
        x0, x1, row_h = 170, 2310, 130
        xs = [round(x0 + (x1 - x0) * c / cols) for c in range(cols + 1)]
        merges = [(0, 0, 2, 1), (0, 1, 1, 3), (0, 3, 1, 5)] if key == 'card02' else []
        # Draw each actual cell once, including spanning cells.
        for r, row in enumerate(values):
            for c, text in enumerate(row):
                covering = next((m for m in merges if m[0] <= r < m[2] and m[1] <= c < m[3]), None)
                if covering and (r, c) != covering[:2]:
                    continue
                r2, c2 = covering[2:] if covering else (r + 1, c + 1)
                box = (xs[c], y + r * row_h, xs[c2], y + r2 * row_h)
                draw.rectangle(box, outline=0, width=3)
                font = body
                assert draw.textlength(text, font=font) < box[2] - box[0] - 20, text
                draw.text(((box[0] + box[2]) / 2, (box[1] + box[3]) / 2),
                          text, font=font, fill=0, anchor='mm')
        y += rows * row_h + 85
        y = paragraph('Примечания', y) + 25
        for number, note in enumerate(contexts[key]['notes'], 1):
            y = paragraph(f'{number}. {note}', y) + 28
        assert y < 3270, (key, y)
        paragraph('Учебная карта для тестирования OCR', 3300, small)
        filename = key + '_scan.png'
        image.save(output / filename, dpi=(300, 300))
        pages.append(image)
        manifest.append(dict(file=filename, card=key, dpi=300, pixels=list(image.size),
                             origin='programmatic reconstruction of photographed teaching card',
                             font=font_path.name))
    bilevel = [page.convert('1', dither=Image.Dither.NONE) for page in pages]
    bilevel[0].save(output / 'cards_300dpi.tiff', save_all=True, append_images=bilevel[1:],
                    dpi=(300, 300), compression='raw')
    (output / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, default=Path(__file__).parent / 'fixtures/clean_scans')
    parser.add_argument('--font', type=Path, default=Path('C:/Windows/Fonts/arial.ttf'))
    args = parser.parse_args()
    generate(args.output, args.font)
