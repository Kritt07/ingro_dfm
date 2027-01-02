"""Verify that the persistent worker and CLI agree on page boundaries and text."""
import io
from pathlib import Path

import cv2
import numpy as np
import pytest

from normdoc2json.ocr_engine import TesseractEngine


def engine_for_test(monkeypatch):
    def run(self, args):
        if '--list-langs' in args:
            return 'rus\neng\n'
        return ('level\tpage_num\tblock_num\tpar_num\tline_num\tleft\ttop\twidth\theight\tconf\ttext\n'
                '5\t1\t1\t1\t1\t2\t3\t10\t12\t94\t2,5\n')
    monkeypatch.setattr(TesseractEngine, '_run', run)
    return TesseractEngine(executable='test')


@pytest.mark.parametrize('bad', [b'', (100).to_bytes(8, 'little') + b'broken'])
def test_dead_worker_falls_back_to_cli_for_current_and_future_images(monkeypatch, bad):
    engine = engine_for_test(monkeypatch)
    engine._library = Path('mock.dll')
    released = []

    class Worker:
        stdin = io.BytesIO()
        stdout = io.BytesIO(bad)

        def kill(self):
            raise AssertionError('unexpected timeout')

    engine._worker = Worker()
    engine._cleanup = lambda: released.append(True)
    for _ in range(2):
        assert engine.recognize(np.zeros((40, 100), np.uint8))[0].text == '2,5'
    assert engine._worker is None and engine._library is None
    engine.close()
    assert released == [True]


def test_cli_can_be_forced(monkeypatch, tmp_path):
    monkeypatch.setenv('INGRO_OCR_BACKEND', 'cli')
    engine_for_test(monkeypatch)
    (tmp_path / 'libtesseract-5.dll').touch()
    engine = TesseractEngine(executable=tmp_path / 'tesseract.exe', tessdata=tmp_path)
    assert engine._library is None
    engine.close()


@pytest.mark.normatives_ocr
def test_worker_reuses_models_and_matches_cli(monkeypatch):
    import os
    if os.name != 'nt' or os.getenv('INGRO_RUN_NORMATIVES_OCR') != '1':
        pytest.skip('Opt-in Windows Tesseract 5 check')
    monkeypatch.delenv('INGRO_OCR_BACKEND', raising=False)
    native = TesseractEngine()
    if not native._library:
        pytest.skip('Native Tesseract 5 or model directory unavailable')
    monkeypatch.setenv('INGRO_OCR_BACKEND', 'cli')
    cli = TesseractEngine()
    images = []
    for text in ['1,8', '19', '1,95']:
        image = np.full((64, 140), 255, np.uint8)
        cv2.putText(image, text, (12, 44), 0, 1.1, 0, 2)
        images.append(image)
    try:
        assert native.recognize_batch(images, 7) == cli.recognize_batch(images, 7)
        proc = native._worker
        assert proc is not None
        assert native.recognize_header(images[0]) == cli.recognize_header(images[0])
        assert native.recognize(images[1], 7) == cli.recognize(images[1], 7)
        assert native._worker is proc
    finally:
        native.close()
    assert proc.poll() is not None
