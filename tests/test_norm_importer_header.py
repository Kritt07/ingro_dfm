from pathlib import Path
from docx import Document
import openpyxl
from norm_importer.cli import _parse_spreadsheet_file
from norm_importer.header_parser import extract_formula, parse_card_header
from norm_importer.office_parser import parse_office_file


def test_parse_card_header_full_ounv_metadata():
    """Проверка извлечения всех атрибутов шапки из эталонной карты ОУНВ (Приложение А ТЗ)."""
    lines = [
        "Карта 04. Неполное штучное время. Сверление отверстий, Rz80, 14...12 квалитет",
        "Тип производства: Единичное и мелкосерийное",
        "Оборудование: Вертикально- и радиально-сверлильные станки",
        "Обрабатываемый материал: Чугун серый, HB 1.76-2.15 ГПа",
        "Материал режущей части инструмента: Р6М5",
        "Формула расчета: T = (Ttbl + Tvid) * Ktch * Kkotv * Kgest",
    ]

    parsed = parse_card_header(lines, fallback_stem="OUNV_MPC1", card_index=4)

    assert parsed.card_id == "OUNV_MPC1_CARD_04"
    assert "Карта 04" in parsed.card_title
    assert parsed.calculation_formula == "(Ttbl + Tvid) * Ktch * Kkotv * Kgest"
    assert parsed.result_unit == "min"

    app_cond = parsed.applicability
    assert app_cond.operation_type == "Сверление"
    assert app_cond.production_type == "Единичное и мелкосерийное"
    assert "Чугун серый" in (app_cond.material_group or "")
    assert "сверлильные станки" in (app_cond.equipment_filter or "").lower()
    assert app_cond.tool_material == "Р6М5"
    assert app_cond.extra_params["roughness_rz"] == "80"
    assert app_cond.extra_params["it_grade"] == "14...12"


def test_extract_formula_variations():
    """Проверка нормализации формул с разными символами умножения и локалью."""
    assert extract_formula(["T_sht = (t_o + t_v * K1v) × 1,08"]) == "(t_o + t_v * K1v) * 1.08"
    assert extract_formula(["Без формулы в тексте"]) == "Ttbl"


def test_office_parser_uses_header_parser(tmp_path: Path):
    """Интеграционный тест: проверка извлечения Ra, квалитета и инструмента из .docx."""
    docx_path = tmp_path / "tok2003_karta43.docx"
    doc = Document()
    doc.add_paragraph("Карта 43. Точение чистовое, Ra 2,5, 9...8 квалитет, 3<L/D<=10")
    doc.add_paragraph("Материал: Сталь 170...210 HB, резец Т15К6")
    doc.add_paragraph("T = Ttbl * Ktv")

    table = doc.add_table(rows=3, cols=3)
    table.cell(0, 0).text = "Диаметр D, мм"
    table.cell(0, 1).text = "25"
    table.cell(0, 2).text = "50"
    table.cell(1, 0).text = "20"
    table.cell(1, 1).text = "0,85"
    table.cell(1, 2).text = "0,90"
    table.cell(2, 0).text = "30"
    table.cell(2, 1).text = "0,92"
    table.cell(2, 2).text = "0,97"

    doc.save(str(docx_path))

    result = parse_office_file(docx_path)
    card = result.cards[0]

    assert card.card_id == "TOK2003_KARTA43_CARD_43"
    assert card.applicability_conditions.operation_type == "Точение"
    assert card.applicability_conditions.tool_material == "Т15К6"
    assert card.applicability_conditions.extra_params["roughness_ra"] == "2.5"
    assert card.applicability_conditions.extra_params["it_grade"] == "9...8"
    assert card.calculation_formula == "Ttbl * Ktv"
    
def test_hardness_and_bilateral_ld_ratio_extraction():
    """Проверка сохранения твёрдости материала и одно-/двусторонних ограничений L/D (ревью Дня 4)."""
    # 1. Двустороннее ограничение L/D и твёрдость в одной строке
    parsed_bilateral = parse_card_header(
        [
            "Карта 43. Точение чистовое, 3<L/D<=10",
            "Материал: Сталь 170...210 HB, резец Т15К6",
        ],
        fallback_stem="TOK2003",
        card_index=43,
    )
    assert parsed_bilateral.applicability.material_group == "Сталь 170...210 HB"
    assert parsed_bilateral.applicability.extra_params["hardness"] == "170...210 HB"
    assert parsed_bilateral.applicability.tool_material == "Т15К6"
    assert parsed_bilateral.applicability.extra_params["ld_ratio"] == "3<L/D<=10"

    # 2. Односторонние и десятичные ограничения L/D
    p_gt = parse_card_header(["Сверление глубоких отверстий L/D > 3"])
    assert p_gt.applicability.extra_params["ld_ratio"] == ">3"

    p_le = parse_card_header(["Точение жестких валов L/D ≤ 10"])
    assert p_le.applicability.extra_params["ld_ratio"] == "≤10"

    p_dec = parse_card_header(["Обработка 0,5 <= L/D < 2,5"])
    assert p_dec.applicability.extra_params["ld_ratio"] == "0.5<=L/D<2.5"


def test_ld_ratio_equality_is_preserved():
    for condition, expected in [("L/D=3", "=3"), ("L / D = 2,5", "=2.5")]:
        parsed = parse_card_header([f"Карта 43. Точение {condition}"])
        assert parsed.applicability.extra_params["ld_ratio"] == expected

def test_xlsx_header_and_formula_integration(tmp_path: Path):
    """P2-01: XLSX с одной заданной осью (столбцы '25 50' без имени оси) сохраняет данные и ставит manual_review."""
    xlsx_path = tmp_path / "sample.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Карта 43 Точение"

    ws.append(["Материал: Сталь 170...210 HB, резец Т15К6, Ra 2,5, 9...8 квалитет, 3<L/D<=10"])
    ws.append(["Формула: T = Ttbl * Ktv"])

    ws.append(["Диаметр D, мм", 25, 50])
    ws.append([20, "0,85", "0,90"])
    ws.append([30, "0,92", "0,97"])
    wb.save(str(xlsx_path))

    doc = _parse_spreadsheet_file(xlsx_path)

    assert doc.source_metadata.requires_manual_review is True
    assert len(doc.source_metadata.warnings) >= 1
    assert len(doc.cards) == 1

    card = doc.cards.pop(0)
    assert card.card_id == "SAMPLE_CARD_43"
    assert card.applicability_conditions.operation_type == "Точение"
    assert card.applicability_conditions.material_group == "Сталь 170...210 HB"
    assert card.applicability_conditions.tool_material == "Т15К6"
    assert card.applicability_conditions.extra_params.get("ld_ratio") == "3<L/D<=10"
    assert card.calculation_formula == "Ttbl * Ktv"
    assert card.table_grid.values_matrix == [[0.85, 0.90], [0.92, 0.97]]


def test_xlsx_two_explicit_axes_no_warnings_and_strict_cli(tmp_path: Path):
    """P2-01: XLSX с двумя явно заданными осями даёт requires_manual_review=False; сомнительный XLSX в --strict даёт exit_code=1."""
    from typer.testing import CliRunner
    from norm_importer.cli import app
    from norm_importer.schema import NormDocDocument

    runner = CliRunner()

    clean_xlsx = tmp_path / "clean_two_axes.xlsx"
    wb1 = openpyxl.Workbook()
    ws1 = wb1.active
    ws1.title = "Карта 04 Сверление"
    ws1.append(["Диаметр D, мм", "Длина отверстия L, мм, до", ""])
    ws1.append(["Диаметр D, мм", 15, 30])
    ws1.append([6, "0,28", "0,45"])
    wb1.save(str(clean_xlsx))

    clean_doc = _parse_spreadsheet_file(clean_xlsx)
    assert clean_doc.source_metadata.requires_manual_review is False
    assert clean_doc.source_metadata.warnings == []

    ambig_xlsx = tmp_path / "ambig.xlsx"
    wb2 = openpyxl.Workbook()
    ws2 = wb2.active
    ws2.append(["Параметр", 10, 20])
    ws2.append([5, "0,5", "0,6"])
    wb2.save(str(ambig_xlsx))

    out_json = tmp_path / "ambig_out.json"
    res = runner.invoke(app, ["-i", str(ambig_xlsx), "-o", str(out_json), "--strict"])
    assert res.exit_code == 1
    assert out_json.exists()
    parsed_json = NormDocDocument.model_validate_json(out_json.read_text(encoding="utf-8"))
    assert parsed_json.source_metadata.requires_manual_review is True
