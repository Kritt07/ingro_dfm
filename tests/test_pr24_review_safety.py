"""Регрессии по повторному ревью PR24: неверный норматив или явный отказ."""
from typing import Literal

import pytest

from calc_engine.cbnt_auto_filter import _lookup_k36, _lookup_k41, _lookup_k43, _lookup_k58_grinding
from norm_importer.core_adapter import UnsafeNormDocumentError, adapt_norm_doc_for_calc_engine
from norm_importer.notes_parser import parse_notes_with_diagnostics
from norm_importer.schema import AxisCondition
from tests.test_norm_importer_pr24_regressions import _make_clean_card36


@pytest.mark.parametrize("allow", [False, True])
@pytest.mark.parametrize("case,diagnostic", [
    ("allowance", "параметры осей"),
    ("unknown_axis", "параметры осей"),
    ("swapped_axes", "параметры осей"),
    ("notes", "поправочные правила"),
    ("formula", "формула"),
    ("exact_row", "exact"),
    ("exact_col", "exact"),
    ("over", "over"),
    ("range", "метка оси"),
    ("range_col", "метка оси"),
    ("over_label", "метка оси"),
    ("one_axis", "Одномерная"),
    ("percent", "единица"),
    ("unsupported_card", "контракт"),
    ("duplicate_card", "явный выбор"),
])
def test_unsupported_semantics_rejected_even_with_source_approval(case, diagnostic, allow):
    doc = _make_clean_card36(values_matrix=[[0.83]])
    card = doc.cards[0]
    grid = card.table_grid
    if case == "allowance":
        grid.col_param_name = "allowance_t_mm"
    elif case == "unknown_axis":
        grid.row_param_name = "row_param"
    elif case == "swapped_axes":
        assert grid.col_param_name is not None
        grid.row_param_name, grid.col_param_name = grid.col_param_name, grid.row_param_name
    elif case == "notes":
        card.notes_and_coefficients, warnings = parse_notes_with_diagnostics(["Умножить время на 1,4."])
        assert card.notes_and_coefficients and not warnings
    elif case == "formula":
        card.calculation_formula = "Ttbl * 1.4"
    elif case == "exact_row":
        grid.row_condition = AxisCondition.EXACT
    elif case == "exact_col":
        grid.col_condition = AxisCondition.EXACT
    elif case == "over":
        grid.row_condition = AxisCondition.OVER
    elif case == "range":
        grid.rows_range = ["5-10"]
    elif case == "range_col":
        grid.cols_range = ["5–10"]
    elif case == "over_label":
        grid.rows_range = ["свыше 10"]
    elif case == "one_axis":
        grid.cols_range = []
        grid.col_param_name = None
    elif case == "percent":
        card.result_unit = "pct"
    elif case == "unsupported_card":
        card.card_id, card.card_title = "KARTA_50", "Карта 50"
    elif case == "duplicate_card":
        doc.cards.append(card.model_copy(deep=True))
    with pytest.raises(UnsafeNormDocumentError, match=diagnostic):
        adapt_norm_doc_for_calc_engine(doc, allow_unreviewed=allow)


@pytest.mark.parametrize("number,lookup", [(36, _lookup_k36), (41, _lookup_k41), (43, _lookup_k43), (58, _lookup_k58_grinding)])
def test_supported_dl_contract_uses_imported_values(number, lookup):
    doc = _make_clean_card36(values_matrix=[[0.42, 0.55], [0.61, 0.78]], rows_range=[20, 40], cols_range=[25, 50])
    card = doc.cards[0]
    card.card_id, card.card_title = f"KARTA_{number}", f"Карта {number}"
    unit_cases: list[tuple[int, Literal["min", "hour"]]] = [(1, "min"), (60, "hour")]
    for scale, unit in unit_cases:
        card.result_unit = unit
        tables = adapt_norm_doc_for_calc_engine(doc)
        extra = (1,) if number == 36 else ()
        assert lookup(tables, 15, 20, *extra) == pytest.approx(0.42 * scale)
        assert lookup(tables, 35, 40, *extra) == pytest.approx(0.78 * scale)
    card.result_unit = "min"
    card.table_grid.values_matrix[0][0] = 0.91
    assert lookup(adapt_norm_doc_for_calc_engine(doc), 15, 20, *extra) == 0.91


def test_coefficient_name_does_not_replace_unknown_condition():
    rules, warnings = parse_notes_with_diagnostics(["При диаметре свыше 10 мм Кгл = 1,2."])
    assert len(rules) == 1 and rules[0].factor == 1.2
    assert rules[0].condition_key.startswith("unparsed_condition_")
    assert "диаметре свыше 10 мм" in str(rules[0].condition_value)
    assert warnings


@pytest.mark.parametrize("text,key", [
    ("При L / D > 3 принять Кж = 1,3", "l_to_d_ratio_gt_3"),
    ("Для глухого отверстия Кгл = 1,2", "is_blind_hole"),
    ("Для нежёстких деталей Кж = 1,3", "is_non_rigid"),
])
def test_explicit_condition_is_preserved_without_invented_flags(text, key):
    rules, warnings = parse_notes_with_diagnostics([text])
    assert len(rules) == 1
    assert rules[0].condition_key == key
    assert rules[0].condition_value is True
    assert not warnings


def test_unknown_named_coefficient_condition_reaches_cli_strict(tmp_path):
    from docx import Document
    from typer.testing import CliRunner
    from norm_importer.cli import app
    from norm_importer.schema import NormDocDocument

    source, output = tmp_path / "card.docx", tmp_path / "card.json"
    document = Document()
    document.add_paragraph("Карта 36. Точение")
    document.add_paragraph("Формула: T = Ttbl")
    table = document.add_table(rows=2, cols=2)
    for row, values in zip(table.rows, [["Диаметр D, мм", "Длина L до 50 мм"], ["20", "0,83"]]):
        for cell, value in zip(row.cells, values):
            cell.text = value
    document.add_paragraph("Примечание: При диаметре свыше 10 мм Кгл = 1,2.")
    document.save(source)
    result = CliRunner().invoke(app, ["-i", str(source), "-o", str(output), "--strict"])
    assert result.exit_code == 1
    parsed = NormDocDocument.model_validate_json(output.read_bytes())
    assert parsed.source_metadata.requires_manual_review
    assert any("Неподдержанное условие" in warning for warning in parsed.source_metadata.warnings)
    assert parsed.cards[0].notes_and_coefficients[0].condition_key.startswith("unparsed_condition_")
