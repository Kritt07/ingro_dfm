"""Загрузчик справочников и базы знаний ИнГРО v2.0."""
import json
import logging
import os
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Iterator, Optional

logger = logging.getLogger(__name__)

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
DATABASE_DIR = Path(__file__).resolve().parent
CBNT_CARDS_DIR = DATABASE_DIR / "cbnt_cards"
LEGACY_DATA_DIR = PACKAGE_ROOT / "data"


def _resolve_card_path(filename: str) -> Path:
    primary = CBNT_CARDS_DIR / filename
    if primary.is_file():
        return primary
    fallback = LEGACY_DATA_DIR / filename
    if fallback.is_file():
        return fallback
    raise FileNotFoundError(f"Файл справочника не найден: {primary} / {fallback}")

_ACTIVE_IMPORTED_TURNING_DB: Optional[Path] = None

@contextmanager
def use_imported_turning_db(json_path: Optional[Path | str]) -> Iterator[None]:
    """Временно переключает штатный load_turning_db() на импортированный JSON-файл нормативов."""
    prev = os.environ.get("INGRO_IMPORTED_TURNING_DB")
    if json_path is not None:
        os.environ["INGRO_IMPORTED_TURNING_DB"] = str(Path(json_path).resolve())
    else:
        os.environ.pop("INGRO_IMPORTED_TURNING_DB", None)
    try:
        yield
    finally:
        if prev is not None:
            os.environ["INGRO_IMPORTED_TURNING_DB"] = prev
        else:
            os.environ.pop("INGRO_IMPORTED_TURNING_DB", None)


def _import_norm_adapter():
    import sys
    pkg_root = str(PACKAGE_ROOT)
    if pkg_root not in sys.path:
        sys.path.insert(0, pkg_root)
    from norm_importer.core_adapter import adapt_norm_doc_for_calc_engine
    from norm_importer.schema import NormDocDocument
    return NormDocDocument, adapt_norm_doc_for_calc_engine


@lru_cache(maxsize=16)
def _load_json_by_stat(path_str: str, mtime_ns: int, size_bytes: int) -> Dict[str, Any]:
    path = Path(path_str)
    logger.debug("Загрузка JSON справочника: %s (mtime=%s, size=%s)", path, mtime_ns, size_bytes)
    with path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)

    if isinstance(data, dict) and "schema_version" in data and "cards" in data:
        NormDocDocument, adapt_norm_doc_for_calc_engine = _import_norm_adapter()
        norm_doc = NormDocDocument.model_validate(data)
        return adapt_norm_doc_for_calc_engine(norm_doc)

    return data


def _load_json_cached(path_str: str) -> Dict[str, Any]:
    path = Path(path_str).resolve()
    st = path.stat()
    return _load_json_by_stat(str(path), st.st_mtime_ns, st.st_size)


def load_norm_cards_json(path: Path | str) -> Dict[str, Any]:
    """Загружает JSON-файл нормативов (старого формата или контракта Приложения А NormDoc2JSON)."""
    return _load_json_cached(str(Path(path).resolve()))


def clear_database_cache() -> None:
    """Сбрасывает кэш JSON-файлов."""
    _load_json_by_stat.cache_clear()

def load_turning_db(custom_path: Optional[Path] = None) -> Dict[str, Any]:
    if custom_path is not None:
        target = Path(custom_path).resolve()
    elif os.environ.get("INGRO_IMPORTED_TURNING_DB"):
        target = Path(os.environ["INGRO_IMPORTED_TURNING_DB"]).resolve()
    else:
        target = _resolve_card_path("Нормативы_токарные.json")
    return _load_json_cached(str(target))

def load_milling_db() -> Dict[str, Any]:
    return _load_json_cached(str(_resolve_card_path("Библиотека_фрезерные.json")))


def load_drilling_db() -> Dict[str, Any]:
    return _load_json_cached(str(_resolve_card_path("ounv_drilling_cards.json")))


def load_materials_db() -> Dict[str, Any]:
    return _load_json_cached(str(DATABASE_DIR / "materials_machinability.json"))


def load_transitions_rules() -> Dict[str, Any]:
    return _load_json_cached(str(DATABASE_DIR / "transitions_rules.json"))


def load_regression_weights(weights_path: Optional[Path] = None) -> Dict[str, Any]:
    path = weights_path or (DATABASE_DIR / "regression_weights.json")
    return _load_json_cached(str(path))


def save_regression_weights(data: Dict[str, Any], weights_path: Optional[Path] = None) -> Path:
    path = weights_path or (DATABASE_DIR / "regression_weights.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    clear_database_cache()
    logger.info("Сохранены обновленные веса регрессии (version=%s): %s", data.get("version"), path)
    return path


def resolve_material_info(material_str: str) -> Dict[str, Any]:
    """Определяет группу материала, k_mat, плотность и MRR по сырой строке из CAD."""
    db = load_materials_db()["materials"]
    norm = (material_str or "").strip().lower()

    # Прямое совпадение ключа enum
    for group_key, info in db.items():
        if group_key.lower() == norm:
            return {"material_group": group_key, **info}

    # Поиск по наиболее длинному алиасу (чтобы "12х18н10т" не перепутался со "12")
    best_match: Optional[tuple[int, str, Dict[str, Any]]] = None
    for group_key, info in db.items():
        for alias in info.get("aliases", []):
            a = alias.lower()
            if a and a in norm:
                cand = (len(a), group_key, info)
                if best_match is None or cand[0] > best_match[0]:
                    best_match = cand

    if best_match is not None:
        _, group_key, info = best_match
        return {"material_group": group_key, **info}

    # Фоллбэк — углеродистая конструкционная сталь
    default_info = db["ST_Carbon"]
    return {"material_group": "ST_Carbon", **default_info}
