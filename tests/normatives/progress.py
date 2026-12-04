"""Summarize JSONL pytest progress, optionally compare the same test IDs.

python tests/normatives/progress.py current.jsonl --baseline baseline.jsonl
"""
import argparse
import json
from collections import Counter
from pathlib import Path


def load(path):
    return {r['test']: r for r in (json.loads(line) for line in path.read_text('utf-8').splitlines())}


def summarize(records):
    pages = {}
    for r in records.values():
        metrics = r.get('properties',{}).get('metrics')
        if metrics:
            pages[metrics['page']] = metrics
    by_book = {}
    for book in sorted({p['book'] for p in pages.values()}):
        subset = [p for p in pages.values() if p['book']==book]
        checked = [p for p in subset if p['numeric_total'] is not None]
        by_book[str(book)] = {
            'pages': len(subset),
            'error_categories': dict(Counter(c for p in subset for c in p['error_categories'])),
            'checked_numeric_cells': sum(p['numeric_total'] for p in checked),
            'correct_numeric_cells': sum(p['numeric_correct'] for p in checked),
            'ocr_elapsed_s': round(sum(p['elapsed_s'] for p in subset),3)}
    return {'test_outcomes': dict(Counter(r['outcome'] for r in records.values())),
            'unique_live_pages': len(pages), 'by_book': by_book,
            'note': 'Numeric counts cover manually checked fragments only. Skips are not passes.'}


def compare(current, baseline):
    common = current.keys() & baseline.keys()
    return {'fixed': sorted(k for k in common if baseline[k]['outcome']=='failed' and current[k]['outcome']=='passed'),
            'regressed': sorted(k for k in common if baseline[k]['outcome']=='passed' and current[k]['outcome']=='failed'),
            'no_longer_executed': sorted(k for k in common if baseline[k]['outcome']!='skipped' and current[k]['outcome']=='skipped'),
            'added': sorted(current.keys()-baseline.keys()), 'missing': sorted(baseline.keys()-current.keys())}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('report',type=Path)
    parser.add_argument('--baseline',type=Path)
    parser.add_argument('--output',type=Path)
    args = parser.parse_args()
    current = load(args.report)
    result = summarize(current)
    if args.baseline:
        result['comparison'] = compare(current,load(args.baseline))
    text = json.dumps(result,ensure_ascii=False,indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(text+'\n',encoding='utf-8')
    print(text)
