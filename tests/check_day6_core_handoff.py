"""Probe actual Appendix A output against the existing shaft calculation consumer.

Exit 1 means the handoff is blocked; this is deliberately not a passing acceptance test.
Only the in-memory loader result is substituted. Database files are never overwritten.
"""
import argparse
import json
import sys
from pathlib import Path
from unittest.mock import patch

# Legacy core imports use the repository directory as a package.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from typer.testing import CliRunner
from norm_importer.cli import app
from norm_importer.schema import NormDocDocument
from ingro_dfm.database.loader import _load_json_cached
from ingro_dfm.calc_engine import cbnt_auto_filter
from ingro_dfm.cad_addons.nx_addon.nx_brep_extractor import NXBRepExtractor
from ingro_dfm.core_schema.part_passport import GeometryType
from tests.fixtures.cad_snapshots import build_shaft_coupling_snapshot_dict


def check(folder):
    folder.mkdir(parents=True, exist_ok=True)
    source = folder / 'turning.txt'
    source.write_text('Карта 36. Точение наружных цилиндрических поверхностей\n'
                      '| D_max | 25 | 50 | 100 |\n'
                      '| 20 | 0,43 | 0,47 | 0,56 |\n'
                      '| 60 | 0,49 | 0,52 | 0,63 |\n', encoding='utf-8')
    output = folder / 'turning.json'
    conversion = CliRunner().invoke(app, ['-i', str(source), '-o', str(output)])
    if conversion.exit_code:
        raise RuntimeError(conversion.output)
    document = NormDocDocument.model_validate_json(output.read_bytes())
    loaded = _load_json_cached(str(output.resolve()))
    assert loaded == json.loads(document.model_dump_json())
    snapshot = folder / 'shaft.json'
    snapshot.write_text(json.dumps(build_shaft_coupling_snapshot_dict(), ensure_ascii=False), encoding='utf-8')
    passport = NXBRepExtractor().extract_passport(snapshot_json_path=snapshot)
    element = next(e for e in passport.elements if e.geometry_type == GeometryType.CYLINDER_EXT)
    baseline = cbnt_auto_filter.estimate_element_cbnt(passport, element)
    result = dict(schema_valid=True, loader_round_trip=True, part_id=passport.part_id,
                  element_id=element.element_id, baseline_minutes=baseline.total_card_time_min,
                  root_keys=sorted(loaded), compatible=False)
    try:
        with patch.object(cbnt_auto_filter, 'load_turning_db', return_value=loaded):
            trace = cbnt_auto_filter.estimate_element_cbnt(passport, element)
        result.update(compatible=True, imported_minutes=trace.total_card_time_min)
    except (KeyError, TypeError, ValueError) as exc:
        result.update(error_type=type(exc).__name__, error=str(exc))
    (folder / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = check(args.output)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(0 if result['compatible'] else 1)
