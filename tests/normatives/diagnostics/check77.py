"""Run after diagnose.py --page 77. Test the actual export independently of the projection."""
import json
import os
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parent
RESULTS = Path(os.getenv("INGRO_DIAGNOSTICS", ROOT.parents[2] / "reports" / "diagnostics")) / "results77"


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


class Card26(unittest.TestCase):
    def test_export_width(self):
        grid = load(RESULTS / "export.json")["cards"][0]["table_grid"]
        self.assertEqual(grid["rows_range"], [20, 24, 30, 36, 42])
        for diameter, row in zip(grid["rows_range"], grid["values_matrix"], strict=True):
            with self.subTest(diameter=diameter):
                self.assertEqual(len(row), 13, "Expected pitch, eight times and four cutting parameters")

    def test_geometry_projection(self):
        rows = load(RESULTS / "projection.json")["projected"]
        reference = load(ROOT / "reference.json")["b2_p0077"]["rows"]
        self.assertEqual(rows, [row[1:] for row in reference])


if __name__ == "__main__":
    unittest.main()
