"""Run after diagnose.py --page 43 and --page 50. Check saved diagnostic evidence."""
import json
from pathlib import Path
import unittest


def read(page, name):
    path = Path(__file__).resolve().parents[3] / "reports" / "diagnostics" / f"results{page}" / (name + ".json")
    return json.loads(path.read_text(encoding="utf-8"))


class DiagnosticEvidence(unittest.TestCase):
    def test_43_projection_and_reading(self):
        summary = read(43, "summary")
        projection = read(43, "projection")
        matrix = read(43, "export")["cards"][0]["table_grid"]["values_matrix"]
        self.assertEqual(len(matrix), 8)
        self.assertEqual([x["export_columns"] for x in summary["geometry"]["duplicates"]], [[8,9]])
        self.assertEqual([r[:8]+r[9:] for r in matrix], projection["projected"])
        differences = [c["id"] for c in read(43,"geometry")["comparisons"] if not c["match"]]
        self.assertEqual(differences, ["r13_c08"])
        self.assertEqual(len(summary["cases"]),4)
        for case in summary["cases"]:
            value = float(case["tests"]["thin_5"][0][0].replace(",","."))
            self.assertEqual(value,case["expected"])
            if case["id"] == "r13_c08":
                projection["projected"][4][6] = value
        self.assertEqual(projection["projected"],projection["expected"])

    def test_50_depth_and_times(self):
        grid = read(50,"export")["cards"][0]["table_grid"]
        rows = grid["values_matrix"]
        geometry = read(50,"geometry")
        self.assertEqual(geometry["depth_boxes"],1)
        self.assertEqual(geometry["depth_text"],["1... 1,8"]*6)
        self.assertEqual([row[0] for row in rows],[None]*6)
        tests = geometry["range_tests"]
        self.assertIn("error",tests["1... 1,8"])
        parsed = tests["1–1,8"]["parsed"]
        self.assertEqual([[parsed]+row[1:] for row in rows],read(50,"projection")["expected"])


if __name__ == "__main__":
    unittest.main()
