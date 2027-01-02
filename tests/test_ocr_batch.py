"""Batching must not change the association between words and input cells."""
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from normdoc2json.cell_reads import run_cell_reads
from normdoc2json.ocr_engine import TesseractEngine


HEADER = 'level\tpage_num\tblock_num\tpar_num\tline_num\tleft\ttop\twidth\theight\tconf\ttext\n'


def test_tiff_keeps_empty_page_and_local_coordinates(monkeypatch):
    images = [np.full((30 + i, 50), i, dtype=np.uint8) for i in range(3)]
    calls = []

    def run(self, args):
        if '--list-langs' in args:
            return 'rus\neng\n'
        calls.append(Path(args[0]))
        assert args[args.index('--psm') + 1] == '7'
        with Image.open(args[0]) as pages:
            assert pages.n_frames == 3
            for i, image in enumerate(images):
                pages.seek(i)
                np.testing.assert_array_equal(np.asarray(pages), image)
        return (HEADER + '1\t1\n5\t1\t1\t1\t1\t3\t4\t10\t12\t94\t2,5\n'
                '1\t2\n1\t3\n5\t3\t1\t1\t1\t1\t2\t8\t9\t87\t7\n')

    monkeypatch.setattr(TesseractEngine, '_run', run)
    engine = TesseractEngine(executable='test')
    first, blank, last = engine.recognize_batch(images, psm=7)
    assert len(calls) == 1 and not calls[0].exists()
    assert not blank and first[0].text == '2,5'
    assert last[0].text == '7' and last[0].bbox == (1, 2, 9, 11)
    assert last[0].confidence == .87


@pytest.mark.parametrize('bad', ['1\t1\n', '1\t2\n1\t1\n', '1\t1\n5\t2\n1\t2\n'])
def test_invalid_page_mapping_is_rejected(bad):
    with pytest.raises(ValueError):
        TesseractEngine._parse_tsv(HEADER + bad, 2)


@pytest.mark.parametrize('failure', ['none', 'timeout', 'truncated'])
def test_dependent_reads_and_failure_recovery(failure):
    result = {}
    batches = []

    class Engine:
        def recognize_batch(self, images, psm):
            batches.append((psm, len(images)))
            if failure == 'timeout':
                raise subprocess.TimeoutExpired('ocr', 10)
            if failure == 'truncated':
                return ['wrong'] * (len(images) - 1)
            return [i + psm for i in images]

        def recognize(self, image, psm):
            assert failure != 'none'
            return image + psm

    def read(i):
        value = yield i, 7
        if i % 2:
            value = yield value, 13
        result[i] = value

    run_cell_reads(range(130), read, Engine())
    assert result == {i: i + (20 if i % 2 else 7) for i in range(130)}
    if failure == 'none':
        assert batches == [(7, 128), (13, 64), (7, 2), (13, 1)]


def test_failed_retry_only_affects_its_own_cell():
    class Engine:
        def recognize_batch(self, images, psm):
            raise RuntimeError('batch unavailable')

        def recognize(self, image, psm):
            if image == 1:
                raise RuntimeError('bad input')
            return image

    result = {}

    def read(i):
        try:
            result[i] = yield i, 7
        except RuntimeError:
            result[i] = None

    run_cell_reads(range(3), read, Engine())
    assert result == {0: 0, 1: None, 2: 2}


def test_header_language_is_isolated_from_standard_psm6():
    class Engine:
        header_lang = 'rus+Latin'

        def recognize_batch(self, images, psm, lang=None):
            assert psm == 6
            return [(image, lang) for image in images]

    result = {}

    def read(i):
        result[i] = yield i, 'header' if i % 2 else 6

    run_cell_reads(range(4), read, Engine())
    assert result == {0: (0, None), 1: (1, 'rus+Latin'), 2: (2, None), 3: (3, 'rus+Latin')}
