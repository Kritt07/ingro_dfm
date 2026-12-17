"""Build portable fixtures from existing runs; never use OCR output as ground truth.

python tests/normatives/build_corpus.py --runs ../output --sources PATH
"""
import argparse
import hashlib
import json
import math
from pathlib import Path

import pymupdf

DEST = Path(__file__).parents[1] / 'fixtures' / 'normatives'
RUNS = {1: 'normatives_full_run_2026-12-02', 2: 'normatives_full_run_2026-12-02',
        3: 'normatives_34_2026-12-03', 4: 'normatives_34_2026-12-03'}
PRIORITY = {1: [151], 2: [77], 3: [12, 110, 272],
            4: [19, 23, 28, 46, 49, 63, 69, 74, 80, 88, 93, 97, 103,
                105, 108, 128, 131, 138, 147]}


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def build(runs, sources, destination):
    population, cases, pages, books = [], [], [], []
    destination.mkdir(parents=True, exist_ok=True)
    for book, run in RUNS.items():
        folder = runs / run
        original = next(f for f in json.loads((folder / 'manifest.json').read_text('utf-8'))['files']
                        if f['id'] == book)
        source = sources / original['name']
        assert sha(source) == original['sha256'], f'Source changed: {source}'
        raw = {}
        candidates = []
        for path in sorted((folder / f'book_{book}' / 'input').rglob('*.page-*.json')):
            data = json.loads(path.read_text('utf-8'))
            page = data['page_number']
            raw[page] = data
            for index, table in enumerate(data['tables'], 1):
                item = {'id': f'b{book}_p{page:04d}_t{index}', 'book': book,
                        'source_page': page, 'observed_table': index,
                        'observed_shape': [len(table['values']), len(table['values'][0])],
                        'observed_bbox': table['bbox']}
                candidates.append(item)
        quota = math.ceil(len(candidates) * .2)
        chosen = [c for c in candidates if c['source_page'] in PRIORITY[book]
                  and c['observed_table'] == 1]
        rest = sorted((c for c in candidates if c not in chosen),
                      key=lambda c: hashlib.sha256(('normatives-v1:' + c['id']).encode()).hexdigest())
        chosen += rest[:quota - len(chosen)]
        assert len(chosen) == quota
        for c in chosen:
            cases.append({**c, 'selection': 'sample'})
        if book == 3:
            for page in [179, 268]:
                cases.append({'id': f'b3_p{page:04d}_missed', 'book': 3,
                              'source_page': page, 'selection': 'extra_missed_table'})
        selected_pages = sorted({c['source_page'] for c in cases if c['book'] == book})
        pdf_name = f'book_{book}.pdf'
        target = destination / pdf_name
        with pymupdf.open(source) as src, pymupdf.open() as out:
            for page in selected_pages:
                out.insert_pdf(src, from_page=page-1, to_page=page-1)
            out.set_metadata({'title': f'Normatives regression corpus: book {book}'})
            out.save(target, garbage=4, deflate=True)
        for position, page in enumerate(selected_pages, 1):
            data = raw[page]
            pages.append({'id': f'b{book}_p{page:04d}', 'book': book, 'source_page': page,
                          'pdf': pdf_name, 'fixture_page': position,
                          'observed_tables': len(data['tables']),
                          'sample_ids': [c['id'] for c in cases if c['book'] == book and c['source_page'] == page]})
            if book == 4 and page in [46, 74]:
                # Historical input for the header-handoff unit regression ONLY.
                data['source_file'] = original['name']
                data['warnings'] = []
                write(destination / 'observed' / f'b4_p{page:04d}.json', data)
        books.append({'book': book, 'source_name': original['name'], 'source_sha256': sha(source),
                      'source_pages': original['pages_expected'], 'observed_pages': len(raw),
                      'observed_page_numbers': sorted(raw), 'population': len(candidates), 'sample': quota,
                      'fixture_pdf': pdf_name, 'fixture_sha256': sha(target), 'fixture_pages': len(selected_pages),
                      'historical_run': run})
        population.extend(candidates)
    write(destination / 'population.json', population)
    write(destination / 'manifest.json', {
        'version': 1, 'selection_fraction': .2,
        'denominator': 'Detected regions in available historical runs, NOT all real tables in the books.',
        'selection_method': 'Known failures first; remaining slots by SHA256(normatives-v1:<id>), ceil per book.',
        'historical_commit': '1b7ccca2544e2b5895397b229d61631dda107b95',
        'books': books, 'cases': sorted(cases, key=lambda c: c['id']), 'pages': pages})
    print(f'{len(population)} observed regions; {len(cases)} cases; {len(pages)} source pages')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runs', type=Path, required=True)
    parser.add_argument('--sources', type=Path, required=True)
    parser.add_argument('--destination', type=Path, default=DEST)
    args = parser.parse_args()
    build(args.runs, args.sources, args.destination)
