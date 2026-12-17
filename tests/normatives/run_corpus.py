"""Run all four books, with isolated per-book logs and a combined JSONL report.

python tests/normatives/run_corpus.py --workers 2 --report-dir reports/normatives
"""
import argparse
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workers', type=int, choices=[1,2], default=1)
    parser.add_argument('--report-dir', type=Path, default=Path('reports/normatives'))
    args = parser.parse_args()
    folder = args.report_dir.resolve()
    folder.mkdir(parents=True, exist_ok=True)

    def run(book):
        env = dict(os.environ, INGRO_RUN_NORMATIVES_OCR='1',
                   INGRO_NORMATIVES_REPORT=str(folder / f'book_{book}.jsonl'),
                   INGRO_NORMATIVES_CAPTURE=str(folder / 'raw'),
                   PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1')
        env.setdefault('OMP_THREAD_LIMIT','1')
        command = [sys.executable,'-B','-m','pytest','tests/normatives/test_live.py',
                   '-k',f'b{book}_','-q','--tb=short','-p','no:cacheprovider']
        with (folder / f'book_{book}.log').open('w',encoding='utf-8') as log:
            result = subprocess.run(command,cwd=REPO,env=env,stdout=log,stderr=subprocess.STDOUT)
        print(f'Book {book}: pytest exit {result.returncode}',flush=True)
        return book,result.returncode

    results = {}
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for future in as_completed([pool.submit(run,b) for b in range(1,5)]):
            book,code = future.result()
            results[book] = code
    combined = folder / 'live.jsonl'
    combined.write_text(''.join((folder / f'book_{b}.jsonl').read_text('utf-8')
                               for b in range(1,5) if (folder / f'book_{b}.jsonl').exists()),encoding='utf-8')
    subprocess.run([sys.executable,str(Path(__file__).with_name('progress.py')),str(combined),
                    '--output',str(folder / 'live.summary.json')],check=True)
    (folder / 'run.json').write_text(json.dumps({'workers':args.workers,'book_exit_codes':results},indent=2),encoding='utf-8')
    return 2 if any(code not in (0,1) for code in results.values()) else int(any(results.values()))


if __name__ == '__main__':
    raise SystemExit(main())
