from pathlib import Path
from typing import Optional
import logging

from norm_importer.cli import process_single_file
from norm_importer.logger import setup_logger
from norm_importer.schema import NormDocDocument


def convert_document(
    file_path: Path | str,
    *,
    ocr_lang: str = "rus+eng",
    debug_images: bool = False,
    logger: Optional[logging.Logger] = None,
) -> NormDocDocument:
    """
    Публичный библиотечный API полного преобразования документа любого поддерживаемого
    формата в валидированный NormDocDocument (идентичен маршруту CLI).
    """
    active_logger = logger or setup_logger()
    return process_single_file(
        file_path=Path(file_path),
        ocr_lang=ocr_lang,
        debug_images=debug_images,
        logger=active_logger,
    )
