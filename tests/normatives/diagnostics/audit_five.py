"""Compare the five actual exports to the transcription without changing the grids."""
import json
from pathlib import Path
import sys
from zipfile import ZipFile, ZIP_DEFLATED

from norm_importer.schema import NormDocDocument


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def audit(folder):
    """Write all comparisons, retaining the original OCR coordinates."""
    reference = read(Path(__file__).with_name("reference.json"))
    comparisons = []
    summary = {}
    for page in (43, 44, 48, 50, 77):
        source = folder / f"results{page}"
        doc = NormDocDocument.model_validate_json((source / "export.json").read_bytes())
        card, = doc.cards
        grid = card.table_grid
        rows = reference[f"b2_p{page:04}"]["rows"]
        table = read(source / "trace.json")["page"]["tables"][0]
        indices = [i for i, row in enumerate(table["values"], 1) if str(row[0]).isdigit()]
        cells = {entry["id"]: entry for entry in read(source / "cells.json")}
        physical = table["cell_bboxes"]
        start = len(comparisons)
        for i, (raw, expected, diameter, actual) in enumerate(
                zip(indices, rows, grid.rows_range, grid.values_matrix, strict=True), 1):
            if diameter != expected[0] or float(table["values"][raw-1][0]) != diameter:
                raise ValueError(f"{page}, row {i}: incorrect diameter")
            boxes = physical[raw-1]
            columns = [j for j in range(1, len(boxes)) if boxes[j] and boxes[j] != boxes[j-1]]
            for j, (col, target, value) in enumerate(zip(columns, expected[1:], actual, strict=True), 1):
                if isinstance(target, str):
                    target = [float(bound) for bound in target.split("..")]
                key = f"r{raw:02}_c{col+1:02}"
                comparisons.append(dict(page=page, row=i, column=j, diameter=diameter,
                                        source_cell=key, bbox=cells[key]["box"], expected=target,
                                        actual=value, match=value == target))
        checked = comparisons[start:]
        summary[page] = dict(rows=len(rows), columns=len(grid.cols_range), total=len(checked),
                             matched=sum(entry["match"] for entry in checked),
                             empty=sum(entry["expected"] is None for entry in checked),
                             review=doc.source_metadata.requires_manual_review)
    for name, data in (("comparisons", comparisons), ("summary", summary)):
        (folder / f"{name}.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(summary)
    if not all(item["match"] for item in comparisons):
        raise ValueError("See comparisons.json for mismatches")
    with ZipFile(folder / "book2-handoff.zip", "w", ZIP_DEFLATED) as archive:
        for page in summary:
            for name in ("input.pdf", "grid.png", "gray.png", "cells.json", "export.json", "reference.json"):
                archive.write(folder / f"results{page}" / name, f"{page}/{name}")
        for name in ("summary.json", "comparisons.json"):
            archive.write(folder / name, name)
        archive.writestr("README.txt", """Книга 2. Папки названы по исходным страницам.
input.pdf — извлечённая страница, gray.png — подготовленный скан, grid.png — сетка.
В comparisons.json row и column — позиции в values_matrix с 1. Диаметр проверен отдельно.
source_cell — номер ячейки исходной сетки с учётом шапки. bbox — координаты чтения
на gray.png в пикселях от левого верхнего угла (слева, сверху, справа, снизу).
В cells.json grid_box относится к сетке, box — к области чтения.
Сравнение позиционное. Подписи осей, единицы и условия требуют проверки.
На стр. 77 раздел коэффициентов находится в предупреждениях, не применять автоматически.
""")


if __name__ == "__main__":
    audit(Path(sys.argv[1]))
