"""Run the daily OCR regression suite and retain a dated JUnit report."""
from datetime import datetime
import os
from pathlib import Path
import subprocess
import sys


def main():
    """Run offline with the project interpreter, including live book exports."""
    root = Path(__file__).resolve().parents[3]
    report = root / "reports" / "daily" / datetime.now().strftime("%Y%m%d-%H%M%S.xml")
    report.parent.mkdir(parents=True, exist_ok=True)
    return subprocess.call([
        sys.executable, "-m", "pytest", "-q", "--tb=short", "--durations=5",
        f"--junitxml={report}", "tests/test_ocr_tables.py", "tests/test_numeric_ocr.py",
        "tests/test_ocr_pipeline.py", "tests/test_header_ocr.py", "tests/test_ocr_engine.py",
        "tests/normatives/test_page44.py", "tests/test_local_table_notes.py",
        "tests/test_norm_importer_schema.py", "tests/test_norm_importer_grid_mapper.py",
    ], cwd=root, env={**os.environ, "INGRO_RUN_NORMATIVES_OCR": "1"})


if __name__ == "__main__":
    sys.exit(main())
