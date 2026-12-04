from pathlib import Path
import openpyxl
import pytest
from typer.testing import CliRunner

from norm_importer.cli import _parse_spreadsheet_file, app
from norm_importer.core_adapter import (
    UnsafeNormDocumentError,
    _extract_numeric_axis,
    adapt_norm_doc_for_calc_engine,
)
from norm_importer.notes_parser import parse_notes_with_diagnostics
from norm_importer.pipeline import convert_document
from norm_importer.schema import (
    ApplicabilityConditions,
    AxisCondition,
    ModifierOperation,
    NormCard,
    NormDocDocument,
    SourceFormat,
    SourceMetadata,
    TableGrid,
)


def _make_clean_card36(values_matrix=None, rows_range=None, cols_range=None, row_cond=AxisCondition.UP_TO) -> NormDocDocument:
    return NormDocDocument(
        source_metadata=SourceMetadata(
            source_file="karta36.pdf",
            source_format=SourceFormat.PDF_VECTOR,
            extraction_method="normdoc2json.pdf",
            requires_manual_review=False,
            warnings=[],
        ),
        cards=[
            NormCard(
                card_id="KARTA_36",
                card_title="Карта 36. Точение",
                applicability_conditions=ApplicabilityConditions(operation_type="Точение"),
                calculation_formula="Ttbl",
                table_grid=TableGrid(
                    row_param_name="diameter_d_mm",
                    row_condition=row_cond,
                    col_param_name="allowance_t_mm",
                    col_condition=AxisCondition.UP_TO,
                    rows_range=rows_range or [20.0],
                    cols_range=cols_range or [50.0],
                    values_matrix=values_matrix or [[0.5]],
                ),
            )
        ],
    )


def test_pr24_1_adapter_compatible_with_calc_engine_lookup():
    """PR24-1: адаптер возвращает строки с D_max и times [{'t_max', 'T'}], совместимые с _lookup_k36."""
    from calc_engine.cbnt_auto_filter import _lookup_k36

    doc = _make_clean_card36(values_matrix=[[0.5]], rows_range=[20.0], cols_range=[50.0])
    adapted = adapt_norm_doc_for_calc_engine(doc)

    assert "karta36" in adapted
    res = _lookup_k36(adapted, 10, 25, 1)
    assert res == 0.5


def test_pr24_2_axis_ranges_and_conditions_strict_handling():
    """PR24-2: '5-10' -> [10.0] (не -10.0), 'row_3' и condition='over' отклоняются без подтверждения."""
    assert _extract_numeric_axis(["5-10"], AxisCondition.UP_TO) == [10.0]
    assert _extract_numeric_axis(["5–10"], AxisCondition.UP_TO) == [10.0]

    with pytest.raises(UnsafeNormDocumentError):
        _extract_numeric_axis(["row_3"], AxisCondition.UP_TO)

    doc_over = _make_clean_card36(row_cond=AxisCondition.OVER)
    with pytest.raises(UnsafeNormDocumentError, match="over"):
        adapt_norm_doc_for_calc_engine(doc_over)


def test_pr24_3_notes_parser_extracts_card02_card03_and_compound_depth():
    """PR24-3: извлечение коэффициента 1.4 для глубины, Кгл, Кж, Tvid и составного условия с чугуном."""
    # Карта 02: "свыше 5 до 10 мм умножить время на 1,4"
    r_02, w_02 = parse_notes_with_diagnostics(["При глубине свыше 5 до 10 мм умножить время на 1,4."])
    assert len(r_02) == 1
    item_02 = r_02.pop(0)
    assert item_02.condition_key == "depth_mm_range"
    assert item_02.condition_value == "5-10"
    assert item_02.modifier_operation == ModifierOperation.MULTIPLY
    assert item_02.factor == 1.4

    # Карта 03: Кгл, Кж, Tvid
    r_03, w_03 = parse_notes_with_diagnostics([
        "Для глухого отверстия Кгл = 1,2; для сквозного Кгл = 1,0.",
        "При L / D > 3 принять Кж = 1,3; иначе Кж = 1,0.",
        "Tvid = 0,05 мин при допуске ±0,02 мм; в остальных случаях Tvid = 0.",
    ])
    factors = [r.factor for r in r_03]
    assert 1.2 in factors
    assert 1.0 in factors
    assert 1.3 in factors
    assert 0.05 in factors
    assert 0.0 in factors
    assert len(w_03) >= 1  # ветви "иначе" / "при допуске" помечены диагностикой

    r_comp, w_comp = parse_notes_with_diagnostics(["При глубине 5–10 мм коэффициент 1,4 для чугуна"])
    assert len(r_comp) == 1
    comp_rule = r_comp.pop(0)
    assert comp_rule.condition_key == "compound_condition"
    assert "depth_mm_range=5-10" in str(comp_rule.condition_value)
    assert "material_group=cast_iron" in str(comp_rule.condition_value)
    assert len(w_comp) == 1


def test_pr24_4_range_cell_rejects_silent_averaging():
    """PR24-4: диапазонная ячейка [1.0, 3.0] отклоняется по умолчанию, но работает с явной политикой range_policy."""
    doc_rng = _make_clean_card36(values_matrix=[[[1.0, 3.0]]])

    with pytest.raises(UnsafeNormDocumentError, match="Автоматическое усреднение запрещено"):
        adapt_norm_doc_for_calc_engine(doc_rng)

    adapted_mid = adapt_norm_doc_for_calc_engine(doc_rng, range_policy="mid")
    first_row = adapted_mid["karta36"]["rows"].pop(0)
    assert first_row["times"]["50"] == 2.0

def test_pr24_no_duplicate_warnings_and_api_equals_cli(tmp_path: Path):
    """Проверка отсутствия дубликатов предупреждений в XLSX и равенства convert_document() и CLI."""
    xlsx_path = tmp_path / "no_dups.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Карта 10"
    ws.append(["Параметр", 10, 20])
    ws.append([5, "0,5", "0,6"])
    wb.save(str(xlsx_path))

    doc_api = convert_document(xlsx_path)
    assert len(doc_api.source_metadata.warnings) == len(set(doc_api.source_metadata.warnings))

    out_json = tmp_path / "cli_out.json"
    res = CliRunner().invoke(app, ["-i", str(xlsx_path), "-o", str(out_json)])
    assert res.exit_code == 0
    doc_cli = NormDocDocument.model_validate_json(out_json.read_text(encoding="utf-8"))
    assert doc_api.model_dump() == doc_cli.model_dump()
