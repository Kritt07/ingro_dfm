"""Run after diagnose.py --page 43 and --page 50. Check saved diagnostic evidence."""
import json
import os
from pathlib import Path
import unittest


def read(page, name):
    default = Path(__file__).resolve().parents[3] / "reports" / "diagnostics"
    path = Path(os.getenv("INGRO_DIAGNOSTICS", default)) / f"results{page}" / (name + ".json")
    return json.loads(path.read_text(encoding="utf-8"))


class DiagnosticEvidence(unittest.TestCase):
    def test_43_projection_and_reading(self):
        summary = read(43, "summary")
        projection = read(43, "projection")
        matrix = read(43, "export")["cards"][0]["table_grid"]["values_matrix"]
        self.assertEqual(len(matrix), 8)
        self.assertEqual([x["raw_columns"] for x in summary["geometry"]["duplicates"]], [[8,9]])
        self.assertEqual(matrix, projection["expected"])

    def test_50_depth_and_times(self):
        grid = read(50,"export")["cards"][0]["table_grid"]
        rows = grid["values_matrix"]
        geometry = read(50,"geometry")
        self.assertEqual(geometry["depth_boxes"],1)
        self.assertEqual(geometry["depth_text"],["1... 1,8"]*6)
        self.assertEqual([row[0] for row in rows], [[1, 1.8]]*6)
        for test in geometry["range_tests"].values():
            self.assertEqual(test["parsed"], [1, 1.8])
        self.assertEqual(rows, read(50,"projection")["expected"])


if __name__ == "__main__":
    unittest.main()
