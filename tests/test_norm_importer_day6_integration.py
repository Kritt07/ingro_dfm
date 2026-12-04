from pathlib import Path
from docx import Document
import openpyxl
import pytest
from typer.testing import CliRunner

from calc_engine.cbnt_auto_filter import _lookup_k36
from norm_importer import (
    NormDocDocument,
    UnsafeNormDocumentError,
    adapt_norm_doc_for_calc_engine,
    convert_document,
)
from norm_importer.cli import app
from norm_importer.notes_parser import parse_notes_with_diagnostics
from norm_importer.schema import (
    ApplicabilityConditions,
    AxisCondition,
    ModifierOperation,
    NormCard,
    SourceFormat,
    SourceMetadata,
    TableGrid,
)

runner = CliRunner()


def test_p2_02_notes_card02_card03_and_unparsed_diagnostics():
    """P2-02: извлечение правил карты 02 (глубина 5-10 -> 1.4), карты 03 (Кгл, Кж, Tvid) и диагностика неподдержанных ветвей."""
    # Карта 02: диапазон глубины "свыше 5 до 10 мм" и умножение времени на 1.4
    rules_02, warns_02 = parse_notes_with_diagnostics(
        ["При глубине свыше 5 до 10 мм умножить время на 1,4."]
    )
    assert len(rules_02) == 1
    r02 = rules_02.pop(0)
    assert r02.condition_key == "depth_mm_range"
    assert r02.condition_value == "5-10"
    assert r02.modifier_operation == ModifierOperation.MULTIPLY
    assert r02.factor == 1.4

    # Карта 03: Кгл, Кж, Tvid
    rules_03, warns_03 = parse_notes_with_diagnostics(
        [
            "Для глухого отверстия Кгл = 1,2; для сквозного Кгл = 1,0.",
            "При L / D > 3 принять Кж = 1,3; иначе Кж = 1,0.",
            "Tvid = 0,05 мин при допуске ±0,02 мм; в остальных случаях Tvid = 0.",
        ]
    )
    extracted_factors = [r.factor for r in rules_03]
    assert 1.2 in extracted_factors
    assert 1.0 in extracted_factors
    assert 1.3 in extracted_factors
    assert 0.05 in extracted_factors
    assert 0.0 in extracted_factors
    assert any(r.target_variable == "Tvid" and r.modifier_operation == ModifierOperation.OVERRIDE for r in rules_03)
    assert len(warns_03) >= 1


def test_p2_03_p2_04_library_api_matches_cli_on_two_cards(tmp_path: Path):
    """P2-03 & P2-04: convert_document() и CLI дают идентичный результат и локальную привязку примечаний для 2 карт."""
    docx_path = tmp_path / "two_cards_integration.docx"
    doc = Document()

    # Карта 1
    doc.add_paragraph("Карта 04. Сверление отверстий")
    doc.add_paragraph("Формула: T = Ttbl * Кгл")
    t1 = doc.add_table(rows=2, cols=2)
    t1.cell(0, 0).text = "Диаметр D, мм"
    t1.cell(0, 1).text = "15"
    t1.cell(1, 0).text = "6"
    t1.cell(1, 1).text = "0,28"
    doc.add_paragraph("Примечания: Для глухого отверстия Кгл = 1,2")

    # Карта 2
    doc.add_paragraph("Карта 36. Точение наружное")
    doc.add_paragraph("Формула: T = Ttbl * Кж")
    t2 = doc.add_table(rows=2, cols=2)
    t2.cell(0, 0).text = "Диаметр D, мм"
    t2.cell(0, 1).text = "50"
    t2.cell(1, 0).text = "20"
    t2.cell(1, 1).text = "0,45"
    doc.add_paragraph("Примечания: Для нежёстких деталей Кж = 1,3")

    doc.save(str(docx_path))

    # 1. Вызов публичного библиотечного API
    api_doc = convert_document(docx_path)

    # 2. Вызов CLI
    cli_out = tmp_path / "cli_two_cards.json"
    res = runner.invoke(app, ["-i", str(docx_path), "-o", str(cli_out)])
    assert res.exit_code == 0
    raw_bytes = cli_out.read_bytes()
    assert not raw_bytes.startswith(b"\xef\xbb\xbf"), "JSON должен быть в UTF-8 без BOM"
    cli_doc = NormDocDocument.model_validate_json(raw_bytes.decode("utf-8"))

    # Полная идентичность моделей между API и CLI
    assert api_doc.model_dump() == cli_doc.model_dump()
    assert len(api_doc.cards) == 2

    c1, c2 = api_doc.cards
    assert len(c1.notes_and_coefficients) == 1
    assert c1.notes_and_coefficients.pop(0).factor == 1.2
    assert len(c2.notes_and_coefficients) == 1
    assert c2.notes_and_coefficients.pop(0).factor == 1.3


def test_p2_01_p2_04_xlsx_warnings_no_duplicates_and_strict_exit(tmp_path: Path):
    """P2-01 & P2-04: предупреждения XLSX ставят requires_manual_review=True без дублей и дают exit_code=1 в --strict."""
    xlsx_path = tmp_path / "ambig_sheet.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Карта 36"
    ws.append(["Неизвестная ось", 10, 20])
    ws.append([5, "0,5", "0,6"])
    wb.save(str(xlsx_path))

    out_json = tmp_path / "ambig_sheet.json"
    res = runner.invoke(app, ["-i", str(xlsx_path), "-o", str(out_json), "--strict"])

    assert res.exit_code == 1
    assert out_json.exists()
    doc = NormDocDocument.model_validate_json(out_json.read_text(encoding="utf-8"))
    assert doc.source_metadata.requires_manual_review is True
    assert len(doc.source_metadata.warnings) == len(set(doc.source_metadata.warnings))


def test_p2_05_core_adapter_handoff_and_safety_guards():
    """P2-05: успешный расчёт в ядре по импортированному JSON и запрет расчёта по null / unreviewed / диапазонам."""
    clean_doc = NormDocDocument(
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
                    row_condition=AxisCondition.UP_TO,
                    col_param_name="length_l_mm",
                    col_condition=AxisCondition.UP_TO,
                    rows_range=[20.0, 40.0],
                    cols_range=[25.0, 50.0],
                    values_matrix=[
                        [0.42, 0.55],
                        [0.61, 0.78],
                    ],
                ),
            )
        ],
    )

    adapted = adapt_norm_doc_for_calc_engine(clean_doc)
    assert "karta36" in adapted
    # Проверяем, что расчётное ядро использует именно импортированные значения (0.42 и 0.78)
    assert _lookup_k36(adapted, 15, 20, 1) == 0.42
    assert _lookup_k36(adapted, 35, 40, 1) == 0.78

    # Запрет автоматического расчёта при requires_manual_review=True
    unreviewed_doc = clean_doc.model_copy(deep=True)
    unreviewed_doc.source_metadata.requires_manual_review = True
    with pytest.raises(UnsafeNormDocumentError, match="requires_manual_review=True"):
        adapt_norm_doc_for_calc_engine(unreviewed_doc)

    # Запрет автоматического расчёта при наличии null (None) в ячейке
    null_doc = clean_doc.model_copy(deep=True)
    null_doc.cards[0].table_grid.values_matrix[0][1] = None
    with pytest.raises(UnsafeNormDocumentError, match="null"):
        adapt_norm_doc_for_calc_engine(null_doc)

    # Запрет молчаливого усреднения интервала [1.0, 3.0] без явной политики range_policy
    range_doc = clean_doc.model_copy(deep=True)
    range_doc.cards[0].table_grid.values_matrix[0][0] = [1.0, 3.0]
    with pytest.raises(UnsafeNormDocumentError, match="range_policy"):
        adapt_norm_doc_for_calc_engine(range_doc)
