from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Literal, Optional, Tuple

from norm_importer.schema import AxisCondition, NormCard, NormDocDocument


class UnsafeNormDocumentError(ValueError):
    """Исключение при попытке расчёта по сомнительному документу, матрице с null или неподдержанной оси/диапазону."""


SINGLE_AXIS_RE = re.compile(r"^(?:до\s*)?([+-]?\d+(?:[.,]\d+)?)$", flags=re.IGNORECASE)
COMPOSITE_DT_AXIS_RE = re.compile(
    r"^(?:до\s*)?([+-]?\d+(?:[.,]\d+)?)\s*\|\s*(?:до\s*)?([+-]?\d+(?:[.,]\d+)?)$",
    flags=re.IGNORECASE,
)

def _extract_row_bounds_and_t(
    axis_values: List[Any],
    condition: Optional[AxisCondition],
) -> List[Tuple[float, Optional[float]]]:
    """
    Разбирает ось строк:
    - '20' -> (20.0, None)
    - '20 | 1' -> (20.0, 1.0) (диаметр D_max и глубина резания / припуск t_max).
    """
    if condition != AxisCondition.UP_TO:
        value = condition.value if condition is not None else None
        raise UnsafeNormDocumentError(f"Неподдержанное условие оси: {value}; требуется up_to.")

    parsed: List[Tuple[float, Optional[float]]] = []
    for item in axis_values:
        if isinstance(item, (int, float)):
            parsed.append((float(item), None))
            continue

        if not isinstance(item, str):
            raise UnsafeNormDocumentError(f"Неподдерживаемый тип метки оси: {type(item)}")

        cleaned = item.strip()
        m_single = SINGLE_AXIS_RE.match(cleaned)
        if m_single:
            parsed.append((float(m_single.group(1).replace(",", ".")), None))
            continue

        m_comp = COMPOSITE_DT_AXIS_RE.match(cleaned)
        if m_comp:
            d_val = float(m_comp.group(1).replace(",", "."))
            t_val = float(m_comp.group(2).replace(",", "."))
            parsed.append((d_val, t_val))
            continue

        raise UnsafeNormDocumentError(
            f"Неподдержанная или неоднозначная метка оси '{item}' не может использоваться в автоматическом расчёте."
        )

    if any(not math.isfinite(d) or (t is not None and not math.isfinite(t)) for d, t in parsed):
        raise UnsafeNormDocumentError("Границы оси должны быть конечными числами.")
    if len(set(parsed)) != len(parsed):
        raise UnsafeNormDocumentError("Повторяющиеся границы оси неоднозначны для расчёта.")
    return parsed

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
    Принимает только конечные верхние границы без потери условий интервала.
    """
    if condition != AxisCondition.UP_TO:
        value = condition.value if condition is not None else None
        raise UnsafeNormDocumentError(f"Неподдержанное условие оси: {value}; требуется up_to.")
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

        raise UnsafeNormDocumentError(
            f"Неподдержанная или неоднозначная метка оси '{item}' не может использоваться в автоматическом расчёте."
        )

    if any(not math.isfinite(value) for value in result):
        raise UnsafeNormDocumentError("Границы оси должны быть конечными числами.")
    if len(set(result)) != len(result):
        raise UnsafeNormDocumentError("Повторяющиеся границы оси неоднозначны для расчёта.")
    return result


def _resolve_cell_value(
    cell: Any,
    card_scale: float,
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
) -> Dict[str, Dict[str, Any]]:
    """
    Адаптер таблиц D/L карт 36, 41, 43 и 58 в формат существующего ядра.

    Строки содержат D_max и times={верхняя_граница_L: время_в_минутах}.
    Поддерживаются только up_to, формула Ttbl и отсутствие поправочных правил.
    Остальная семантика отклоняется до расчёта. allow_unreviewed разрешает только
    флаг ручной проверки источника, но не потерю условий, правил или null.
    """
    if doc.source_metadata.requires_manual_review and not allow_unreviewed:
        raise UnsafeNormDocumentError(
            f"Документ '{doc.source_metadata.source_file}' помечен requires_manual_review=True "
            f"(предупреждений: {len(doc.source_metadata.warnings)}). Требуется подтверждение пользователя."
        )

    adapted_tables: Dict[str, Dict[str, Any]] = {}

    for card in doc.cards:
        key = _normalize_card_lookup_key(card)
        if key not in {"karta36", "karta41", "karta43", "karta58"}:
            raise UnsafeNormDocumentError(f"Не поддержан расчётный контракт карты '{card.card_id}'.")
        if key in adapted_tables:
            raise UnsafeNormDocumentError(f"Несколько карт соответствуют ключу '{key}'; требуется явный выбор.")
        if card.notes_and_coefficients:
            raise UnsafeNormDocumentError(f"Карта '{card.card_id}' содержит поправочные правила; ядро не применяет их через этот адаптер.")
        if card.calculation_formula.strip() != "Ttbl":
            raise UnsafeNormDocumentError(f"Неподдержанная формула карты '{card.card_id}': {card.calculation_formula}; поддерживается Ttbl.")
        if card.result_unit not in {"min", "hour"}:
            raise UnsafeNormDocumentError(f"Неподдержанная единица норматива: {card.result_unit}.")
        grid = card.table_grid
        if not grid.cols_range:
            raise UnsafeNormDocumentError("Одномерная таблица не поддерживается потребителем D/L.")
        if (grid.row_param_name, grid.col_param_name) not in {
            ("diameter_d_mm", "length_l_mm"),
            ("diameter_d_mm", "depth_h_mm"),
        }:
            raise UnsafeNormDocumentError(
                f"Неподдержанные параметры осей: {grid.row_param_name}/{grid.col_param_name}; "
                "требуются diameter_d_mm/length_l_mm или diameter_d_mm/depth_h_mm."
            )

        rows_dt = _extract_row_bounds_and_t(card.table_grid.rows_range, card.table_grid.row_condition)
        cols_num = _extract_numeric_axis(grid.cols_range, grid.col_condition)

        card_scale = 60.0 if card.result_unit == "hour" else 1.0

        card_rows_payload: List[Dict[str, Any]] = []
        for r_idx, (row_bound, t_bound) in enumerate(rows_dt):
            row_cells = card.table_grid.values_matrix[r_idx]
            times_map: Dict[str, float] = {}

            for c_idx, col_bound in enumerate(cols_num):
                t_val = _resolve_cell_value(
                    row_cells[c_idx],
                    card_scale,
                    range_policy,
                    card.card_id,
                    r_idx,
                    c_idx,
                )
                col_key = str(int(col_bound)) if col_bound.is_integer() else str(col_bound)
                times_map[col_key] = t_val

            row_dict: Dict[str, Any] = {
                "D_max": row_bound,
                "row_max": row_bound,
                "row_condition": card.table_grid.row_condition.value,
                "card_id": card.card_id,
                "formula": card.calculation_formula,
                "times": times_map,
            }
            if t_bound is not None:
                row_dict["t_max"] = t_bound
            card_rows_payload.append(row_dict)

        adapted_tables[key] = {
            "card_id": card.card_id,
            "card_title": card.card_title,
            "operation_type": card.applicability_conditions.operation_type,
            "formula": card.calculation_formula,
            "rows": card_rows_payload,
        }
    return adapted_tables
