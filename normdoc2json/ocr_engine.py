"""Tesseract TSV adapter; word boxes use prepared-image pixels."""
import csv
import io
import json
import logging
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import weakref
from dataclasses import dataclass

from PIL import Image

_TSV_HEADER = ('level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\t'
               'left\ttop\twidth\theight\tconf\ttext\n')


def _stop_worker(process):
    """Release the worker even if the native library stops responding."""
    if process.poll() is None:
        process.kill()
    process.wait()
    process.stdin.close()
    process.stdout.close()


@dataclass
class OCRWord:
    """Recognized word with pixel rectangle and confidence in [0, 1]."""
    text: str
    bbox: tuple[int, int, int, int]
    confidence: float
    line: tuple[int, int, int]


class TesseractEngine:
    """Run a local Tesseract installation without network access."""

    def __init__(self, lang: str = 'rus+eng', executable: str | Path | None = None,
                 tessdata: str | Path | None = None, timeout: float = 60):
        resolved = str(executable) if executable else shutil.which('tesseract')
        if not resolved and os.name == 'nt':
            candidate = Path(os.environ.get('ProgramFiles', 'C:/Program Files')) / 'Tesseract-OCR/tesseract.exe'
            if candidate.exists():
                resolved = str(candidate)
        if not resolved:
            raise RuntimeError('Tesseract not installed; set executable or add it to PATH')
        self.executable: str = resolved
        self.lang, self.timeout = lang, timeout
        tessdata = tessdata or os.environ.get('INGRO_TESSDATA')
        if not tessdata and (Path(__file__).resolve().parents[1]/'.ocr_models/rus.traineddata').exists():
            tessdata = Path(__file__).resolve().parents[1]/'.ocr_models'
        self.options = ['--tessdata-dir', str(tessdata)] if tessdata else []
        available = self._run(['--list-langs', *self.options]).splitlines()
        self.osd_options = self.options if 'osd' in available else []
        missing = set(lang.split('+')) - set(available)
        if missing:
            raise RuntimeError('Missing Tesseract languages: ' + ', '.join(sorted(missing)))
        self.header_lang = ('rus+Latin' if 'rus' in lang.split('+') else 'Latin') if (
            'Latin' in available and set(lang.split('+')) <= {'rus', 'eng'}) else None
        self._lock = threading.Lock()
        self._worker = None
        self._library = None
        if (os.name == 'nt' and tessdata and Path(resolved).is_absolute()
                and not getattr(sys, 'frozen', False) and os.getenv('INGRO_OCR_BACKEND') != 'cli'):
            library = Path(resolved).with_name('libtesseract-5.dll')
            if library.is_file() and Path(resolved).name.lower() == 'tesseract.exe':
                self._library = library
                self._models = Path(tessdata).resolve()

    def close(self):
        """Stop the persistent worker and release loaded language models."""
        with self._lock:
            if self._worker is not None:
                self._cleanup()
                self._worker = None

    def _native(self, images, psm, lang):
        if not self._library or any(im.ndim != 2 or im.dtype.name != 'uint8' or not im.size
                                    for im in images):
            return None
        with self._lock:
            if not self._library:
                return None
            try:
                if self._worker is None:
                    script = Path(__file__).with_name('_tess_worker.py').resolve()
                    self._worker = subprocess.Popen(
                        [sys.executable, '-I', str(script), str(self._library)],
                        cwd=self._models, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW,
                        env={**os.environ, 'OMP_THREAD_LIMIT': os.getenv('OMP_THREAD_LIMIT', '1')})
                    self._cleanup = weakref.finalize(self, _stop_worker, self._worker)
                proc = self._worker
                timer = threading.Timer(self.timeout, proc.kill)
                timer.start()
                try:
                    header = [lang or self.lang, psm, [im.shape for im in images]]
                    proc.stdin.write(json.dumps(header).encode('ascii') + b'\n')
                    proc.stdin.write(b''.join(im.tobytes() for im in images))
                    proc.stdin.flush()
                    size = int.from_bytes(proc.stdout.read(8), 'little')
                    if not 0 < size <= 64 * 1024**2:
                        raise ValueError('Missing or invalid OCR response')
                    data = proc.stdout.read(size)
                    if len(data) != size:
                        raise ValueError('Truncated OCR response')
                finally:
                    timer.cancel()
                return self._parse_tsv(_TSV_HEADER + data.decode('utf8'), len(images))
            except (OSError, ValueError, KeyError) as exc:
                if self._worker is not None:
                    self._cleanup()
                    self._worker = None
                self._library = None
                logging.getLogger(__name__).warning('Native OCR unavailable, using CLI: %s', exc)
                return None

    def _run(self, args: list[str]) -> str:
        result = subprocess.run([self.executable, *args], capture_output=True,
                                timeout=self.timeout, encoding='utf-8', errors='replace',
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        if result.returncode:
            raise RuntimeError(result.stderr.strip() or 'Tesseract failed')
        return result.stdout

    def recognize(self, image, psm=6, *, lang=None):
        """Recognize an entire image, returning original words and confidence."""
        result = self._native([image], psm, lang)
        if result is not None:
            return result[0]
        with tempfile.TemporaryDirectory(prefix='ingro_ocr_') as folder:
            path = Path(folder) / 'page.png'
            Image.fromarray(image).save(path, dpi=(300, 300))
            raw = self._run([str(path), 'stdout', *self.options, '-l', lang or self.lang,
                             '--oem', '1', '--psm', str(psm), '-c', 'tessedit_create_tsv=1'])
        return self._parse_tsv(raw, 1)[0]

    def recognize_batch(self, images, psm, *, lang=None):
        """Use one lossless TIFF page per patch, keeping page-local boxes."""
        if not images:
            return []
        if len(images) == 1:
            return [self.recognize(images[0], psm=psm, lang=lang)]
        result = self._native(images, psm, lang)
        if result is not None:
            return result
        with tempfile.TemporaryDirectory(prefix='ingro_ocr_') as folder:
            path = Path(folder) / 'cells.tif'
            frames = [Image.fromarray(image) for image in images]
            frames[0].save(path, save_all=True, append_images=frames[1:], dpi=(300, 300))
            raw = self._run([str(path), 'stdout', *self.options, '-l', lang or self.lang,
                             '--oem', '1', '--psm', str(psm), '-c', 'tessedit_create_tsv=1'])
        return self._parse_tsv(raw, len(images))

    @staticmethod
    def _parse_tsv(raw, count):
        pages = [[] for _ in range(count)]
        seen = 0
        for row in csv.DictReader(io.StringIO(raw), delimiter='\t', quoting=csv.QUOTE_NONE):
            if count > 1:
                if row.get('level') == '1':
                    seen += 1
                if not 1 <= seen <= count or row.get('page_num') != str(seen):
                    raise ValueError('Unexpected Tesseract page order')
            if row['level'] != '5' or not row.get('text', '').strip():
                continue
            x, y, w, h = (int(row[k]) for k in ('left', 'top', 'width', 'height'))
            words = pages[seen - 1] if count > 1 else pages[0]
            words.append(OCRWord(row['text'], (x, y, x+w, y+h),
                                 max(0., min(1., float(row['conf']) / 100)),
                                 (int(row['block_num']), int(row['par_num']), int(row['line_num']))))
        if count > 1 and seen != count:
            raise ValueError('Incomplete Tesseract batch')
        return pages

    def recognize_header(self, image, psm=6):
        """Use the broader Latin alphabet only for mixed-script table headers."""
        return self.recognize(image, psm=psm, lang=self.header_lang)

    def orientation(self, image):
        """Clockwise correction and confidence from the system OSD model.

        OSD is optional and independent of the offline text language bundle.
        Missing models or insufficient text leave orientation unresolved.
        """
        with tempfile.TemporaryDirectory(prefix='ingro_orientation_') as folder:
            path = Path(folder) / 'page.png'
            probe = Image.fromarray(image)
            probe.thumbnail((2200,2200))
            probe.save(path, dpi=(150,150))
            try:
                raw = self._run([str(path), 'stdout', *self.osd_options, '--psm', '0', '-l', 'osd'])
            except (RuntimeError, subprocess.TimeoutExpired):
                return 0, 0.
        rotation = re.search(r'Rotate:\s*(\d+)',raw)
        confidence = re.search(r'Orientation confidence:\s*([\d.]+)',raw)
        if not rotation or not confidence:
            return 0, 0.
        return int(rotation[1]), float(confidence[1])
