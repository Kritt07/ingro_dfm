# norm_importer/core_adapter.py
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from norm_importer.schema import ModifierOperation, NormCard, NormDocDocument


class UnsafeNormDocumentError(ValueError):
    """Исключение при попытке расчёта по сомнительному документу или матрице с null без подтверждения."""


def _normalize_card_lookup_key(card: NormCard) -> str:
    """Формирует канонический ключ карты для расчётного ядра (например, 'karta36', 'karta04')."""
    match = re.search(r"(?:karta|card|карта)[_\s№]*(\d+[a-zа-я]?)", f"{card.card_id} {card.card_title}", flags=re.IGNORECASE)
    if match:
        num = match.group(1).lower()
        return f"karta{num}"
    return card.card_id.lower()


def _extract_numeric_axis(axis_values: List[Any]) -> List[float]:
    """Приводит метки оси к числовому списку верхних границ для интерполяции в ядре."""
    result: List[float] = []
    for item in axis_values:
        if isinstance(item, (int, float)):
            result.append(float(item))
        elif isinstance(item, str):

            nums = re.findall(r"[+-]?\d+(?:[.,]\d+)?", item)
            if not nums:
                raise UnsafeNormDocumentError(f"Нечисловая метка оси '{item}' не может использоваться без ручной проверки.")
            last_val = float(nums.pop().replace(",", "."))
            result.append(last_val)
        else:
            raise UnsafeNormDocumentError(f"Неподдерживаемый тип метки оси: {type(item)}")
    return result


def adapt_norm_doc_for_calc_engine(
    doc: NormDocDocument,
    *,
    allow_unreviewed: bool = False,
) -> Dict[str, Dict[str, Any]]:
    """
    Адаптер контракта Приложения А (NormDocDocument) в формат таблиц расчётного ядра.
    Запрещает автоматический расчёт по сомнительным документам и матрицам с null без allow_unreviewed=True.
    """
    if doc.source_metadata.requires_manual_review and not allow_unreviewed:
        raise UnsafeNormDocumentError(
            f"Документ '{doc.source_metadata.source_file}' помечен requires_manual_review=True "
            f"(предупреждений: {len(doc.source_metadata.warnings)}). Требуется подтверждение пользователя."
        )

    adapted_cards: Dict[str, Dict[str, Any]] = {}
    unit_scale = 60.0 if any(c.result_unit == "hour" for c in doc.cards) else 1.0

    for card in doc.cards:
        # Проверка отсутствия null (None) в нормативной матрице
        for r_idx, row in enumerate(card.table_grid.values_matrix):
            for c_idx, cell in enumerate(row):
                if cell is None and not allow_unreviewed:
                    raise UnsafeNormDocumentError(
                        f"Карта '{card.card_id}' содержит пустое значение (null) в ячейке [{r_idx}, {c_idx}]."
                    )

        rows_num = _extract_numeric_axis(card.table_grid.rows_range)
        cols_num = _extract_numeric_axis(card.table_grid.cols_range) if card.table_grid.cols_range else []

        times_matrix: List[List[Optional[float]]] = []
        card_scale = 60.0 if card.result_unit == "hour" else 1.0
        for row in card.table_grid.values_matrix:
            norm_row: List[Optional[float]] = []
            for cell in row:
                if cell is None:
                    norm_row.append(None)
                elif isinstance(cell, list):
                    mid = (float(cell[0]) + float(cell[1])) / 2.0
                    norm_row.append(round(mid * card_scale, 6))
                else:
                    norm_row.append(round(float(cell) * card_scale, 6))
            times_matrix.append(norm_row)

        key = _normalize_card_lookup_key(card)
        adapted_cards[key] = {
            "card_id": card.card_id,
            "card_title": card.card_title,
            "operation_type": card.applicability_conditions.operation_type,
            "formula": card.calculation_formula,
            "row_param": card.table_grid.row_param_name,
            "col_param": card.table_grid.col_param_name,
            "rows": rows_num,
            "cols": cols_num,
            "times": times_matrix,
            "coefficients": [
                {
                    "note_id": r.note_id,
                    "condition_key": r.condition_key,
                    "condition_value": r.condition_value,
                    "operation": r.modifier_operation.value,
                    "target": r.target_variable,
                    "factor": r.factor * (card_scale if r.modifier_operation in {ModifierOperation.ADD, ModifierOperation.SUBTRACT} else 1.0),
                }
                for r in card.notes_and_coefficients
            ],
        }

    return adapted_cards
