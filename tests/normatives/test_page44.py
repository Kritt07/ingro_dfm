"""Regression for the decimal separator on book 2, page 44, card 10."""
import json
import logging
from pathlib import Path

import pytest

from norm_importer.cli import process_single_file
from .diagnostics.diagnose import extract_page


@pytest.mark.normatives_ocr
def test_page44_decimal_time(tmp_path):
    source = extract_page(tmp_path, 44, None)
    document = process_single_file(source, "rus+eng", False, logging.getLogger(__name__))
    output = tmp_path / "output.json"
    document.to_json_file(str(output))
    grid = json.loads(output.read_text(encoding="utf-8"))["cards"][0]["table_grid"]

    reference = Path(__file__).with_name("diagnostics") / "reference.json"
    card = json.loads(reference.read_text(encoding="utf-8"))["b2_p0044"]
    expected_row, = [row for row in card["rows"] if row[:2] == [100, 3]]
    length_index = card["axis"].index(75)
    expected = expected_row[2 + length_index]
    assert expected == 0.9

    # The current grid duplicates the diameter before depth. Keep the same
    # length offset relative to depth when that extra column is removed.
    matches = []
    for diameter, row in zip(grid["rows_range"], grid["values_matrix"], strict=True):
        if diameter != 100:
            continue
        depth_index = 1 if row[0] == diameter else 0
        if row[depth_index] == 3:
            matches.append(row[depth_index + 1 + length_index])
    assert len(matches) == 1, f"Expected one row for D=100, t=3, found {len(matches)}"
    assert matches[0] == expected, (
        f"Book 2, page 44, D=100, t=3, L=75: expected {expected} min, got {matches[0]} min"
    )
