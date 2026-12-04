from __future__ import annotations

import re
from typing import Any, Dict, List, Literal, Optional

from norm_importer.schema import AxisCondition, ModifierOperation, NormCard, NormDocDocument


class UnsafeNormDocumentError(ValueError):
    """Исключение при попытке расчёта по сомнительному документу, матрице с null или неподдержанной оси/диапазону."""


SINGLE_AXIS_RE = re.compile(r"^(?:(?:до|св\.?|свыше)\s*)?([+-]?\d+(?:[.,]\d+)?)$", flags=re.IGNORECASE)
RANGE_AXIS_RE = re.compile(
    r"^([+-]?\d+(?:[.,]\d+)?)\s*(?:\.\.\.|\.\.|-|–|—)\s*([+-]?\d+(?:[.,]\d+)?)$"
)


def _normalize_card_lookup_key(card: NormCard) -> str:
    """Формирует канонический ключ карты для расчётного ядра (например, 'karta36', 'karta04')."""
    match = re.search(
        r"(?:karta|card|карта)[_\s№]*(\d+[a-zа-я]?)",
        f"{card.card_id} {card.card_title}",
        flags=re.IGNORECASE,
    )
    if match:
        return f"karta{match.group(1).lower()}"
    return card.card_id.lower()


def _extract_numeric_axis(axis_values: List[Any], condition: Optional[AxisCondition]) -> List[float]:
    """
    Строго преобразует метки оси в верхние границы (B05/P2-05):
    - '20' / 20.0 -> 20.0
    - '5-10' / '5–10' -> 10.0 (верхняя граница интервала, без трактовки дефиса как минуса)
    - 'row_3' / составные подписи -> отклоняются с UnsafeNormDocumentError.
    """
    result: List[float] = []
    for item in axis_values:
        if isinstance(item, (int, float)):
            result.append(float(item))
            continue

        if not isinstance(item, str):
            raise UnsafeNormDocumentError(f"Неподдерживаемый тип метки оси: {type(item)}")

        cleaned = item.strip()
        m_single = SINGLE_AXIS_RE.match(cleaned)
        if m_single:
            result.append(float(m_single.group(1).replace(",", ".")))
            continue

        m_range = RANGE_AXIS_RE.match(cleaned)
        if m_range:
            low = float(m_range.group(1).replace(",", "."))
            high = float(m_range.group(2).replace(",", "."))
            if low > high:
                raise UnsafeNormDocumentError(f"Обратный порядок границ оси: {cleaned}")
            if condition == AxisCondition.OVER:
                raise UnsafeNormDocumentError(
                    f"Интервал оси '{cleaned}' с условием 'over' требует ручного согласования."
                )
            result.append(high)
            continue

        raise UnsafeNormDocumentError(
            f"Неподдержанная или неоднозначная метка оси '{item}' не может использоваться в автоматическом расчёте."
        )

    return result


def _resolve_cell_value(
    cell: Any,
    card_scale: float,
    allow_unreviewed: bool,
    range_policy: Optional[Literal["min", "max", "mid"]],
    card_id: str,
    r_idx: int,
    c_idx: int,
) -> float:
    """Преобразует значение ячейки в float с запретом молчаливого усреднения диапазонов [low, high]."""
    if cell is None:
        raise UnsafeNormDocumentError(
            f"Карта '{card_id}' содержит пустое значение (null) в ячейке [{r_idx}, {c_idx}]."
        )

    if isinstance(cell, list):
        if len(cell) != 2:
            raise UnsafeNormDocumentError(f"Некорректный диапазон {cell} в карте '{card_id}'.")
        if range_policy is None:
            raise UnsafeNormDocumentError(
                f"Карта '{card_id}' содержит интервальное значение {cell} в ячейке [{r_idx}, {c_idx}]. "
                "Автоматическое усреднение запрещено; задайте явную политику range_policy ('min'|'max'|'mid')."
            )
        low, high = float(cell[0]), float(cell[1])
        if range_policy == "min":
            raw_val = low
        elif range_policy == "max":
            raw_val = high
        elif range_policy == "mid":
            raw_val = (low + high) / 2.0
        else:
            raise UnsafeNormDocumentError(f"Неизвестная политика диапазона: {range_policy}")
        return round(raw_val * card_scale, 6)

    return round(float(cell) * card_scale, 6)


def adapt_norm_doc_for_calc_engine(
    doc: NormDocDocument,
    *,
    allow_unreviewed: bool = False,
    range_policy: Optional[Literal["min", "max", "mid"]] = None,
) -> Dict[str, List[Dict[str, Any]]]:
    """
    Адаптер контракта Приложения А (NormDocDocument) в формат строк-словарей расчётного ядра
    (_lookup_k36 / _lookup_turning_time), где каждая строка содержит D_max/row_max, row_condition
    и вложенный список times: [{'t_max': ..., 'col_condition': ..., 'T': ...}].
    """
    if doc.source_metadata.requires_manual_review and not allow_unreviewed:
        raise UnsafeNormDocumentError(
            f"Документ '{doc.source_metadata.source_file}' помечен requires_manual_review=True "
            f"(предупреждений: {len(doc.source_metadata.warnings)}). Требуется подтверждение пользователя."
        )

    adapted_tables: Dict[str, List[Dict[str, Any]]] = {}

    for card in doc.cards:
        if card.table_grid.row_condition == AxisCondition.OVER and not allow_unreviewed:
            raise UnsafeNormDocumentError(
                f"Карта '{card.card_id}' использует условие оси строк 'over' (свыше), "
                "несовместимое с таблицами 'up_to' без подтверждения."
            )
        if card.table_grid.col_condition == AxisCondition.OVER and not allow_unreviewed:
            raise UnsafeNormDocumentError(
                f"Карта '{card.card_id}' использует условие оси столбцов 'over' (свыше) без подтверждения."
            )

        rows_num = _extract_numeric_axis(card.table_grid.rows_range, card.table_grid.row_condition)
        cols_num = (
            _extract_numeric_axis(card.table_grid.cols_range, card.table_grid.col_condition)
            if card.table_grid.cols_range
            else []
        )

        card_scale = 60.0 if card.result_unit == "hour" else 1.0
        key = _normalize_card_lookup_key(card)

        card_rows_payload: List[Dict[str, Any]] = []
        for r_idx, row_bound in enumerate(rows_num):
            row_cells = card.table_grid.values_matrix[r_idx]
            times_map: Dict[str, float] = {}

            if cols_num:
                for c_idx, col_bound in enumerate(cols_num):
                    t_val = _resolve_cell_value(
                        row_cells[c_idx],
                        card_scale,
                        allow_unreviewed,
                        range_policy,
                        card.card_id,
                        r_idx,
                        c_idx,
                    )
                    col_key = str(int(col_bound)) if col_bound.is_integer() else str(col_bound)
                    times_map[col_key] = t_val
            else:
                t_val = _resolve_cell_value(
                    row_cells[0],
                    card_scale,
                    allow_unreviewed,
                    range_policy,
                    card.card_id,
                    r_idx,
                    0,
                )
                times_map["default"] = t_val

            card_rows_payload.append(
                {
                    "D_max": row_bound,
                    "row_max": row_bound,
                    "row_condition": card.table_grid.row_condition.value,
                    "card_id": card.card_id,
                    "formula": card.calculation_formula,
                    "times": times_map,
                }
            )



        adapted_tables[key] = {
            "card_id": card.card_id,
            "card_title": card.card_title,
            "operation_type": card.applicability_conditions.operation_type,
            "formula": card.calculation_formula,
            "rows": card_rows_payload,
        }


    return adapted_tables