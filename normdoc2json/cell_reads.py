"""Schedule independent OCR requests without changing per-cell retry decisions.

Each cell yields (image, page segmentation mode) and receives its own words.
The header profile uses a separate language model and cannot share numeric batches.
"""
import subprocess


_OCR_ERRORS = (RuntimeError, TimeoutError, subprocess.TimeoutExpired)
_BATCH_ERRORS = _OCR_ERRORS + (ValueError, OSError, KeyError)


def _request(engine, patch, mode):
    if mode == 'header':
        return engine.recognize_header(patch, psm=6)
    return engine.recognize(patch, psm=mode)


def read_single(task, engine, result=None):
    """Drive a single cell synchronously for engines without batching."""
    while True:
        try:
            patch, mode = task.throw(result) if isinstance(result, Exception) else task.send(result)
        except StopIteration as done:
            return done.value
        try:
            result = _request(engine, patch, mode)
        except _OCR_ERRORS as exc:
            result = exc


def run_cell_reads(indices, read_cell, engine, *, limit=128):
    """Bound the number of active crops and suspended retry states."""
    for start in range(0, len(indices), limit):
        _run_cells((read_cell(i) for i in indices[start:start+limit]), engine)


def _run_cells(tasks, engine):
    """Resume each cell only when its previous OCR request has completed."""
    if not callable(getattr(engine, 'recognize_batch', None)):
        for task in tasks:
            read_single(task, engine)
        return
    pending = [(task, None) for task in tasks]
    while pending:
        groups = {}
        for task, result in pending:
            try:
                patch, mode = task.send(result)
            except StopIteration:
                continue
            groups.setdefault(mode, []).append((task, patch))
        pending = []
        for mode, group in groups.items():
            patches = [patch for _, patch in group]
            try:
                if mode == 'header':
                    results = engine.recognize_batch(patches, psm=6, lang=engine.header_lang)
                else:
                    results = engine.recognize_batch(patches, psm=mode)
                if len(results) != len(group):
                    raise ValueError('Missing OCR pages')
            except _BATCH_ERRORS:
                # Never align a truncated batch by position. Retry each request
                # separately and preserve the original per-cell failure policy.
                for task, patch in group:
                    try:
                        result = _request(engine, patch, mode)
                    except _OCR_ERRORS as exc:
                        result = exc
                    read_single(task, engine, result)
                continue
            pending.extend((task, result) for (task, _), result in zip(group, results))
