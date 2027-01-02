"""Private persistent Tesseract 5 worker. stdin carries JSON headers and raw pixels."""
import ctypes as ct
import json
import sys


class API:
    def __init__(self, library):
        dll = ct.CDLL(library)
        ptr, integer, string = ct.c_void_p, ct.c_int, ct.c_char_p

        def bind(name, result, *args):
            fn = getattr(dll, name)
            fn.argtypes, fn.restype = args, result
            return fn

        self.create = bind('TessBaseAPICreate', ptr)
        self.init = bind('TessBaseAPIInit2', integer, ptr, string, string, integer)
        self.mode = bind('TessBaseAPISetPageSegMode', None, ptr, integer)
        self.image = bind('TessBaseAPISetImage', None, ptr, string, integer, integer, integer, integer)
        self.dpi = bind('TessBaseAPISetSourceResolution', None, ptr, integer)
        self.recognize = bind('TessBaseAPIRecognize', integer, ptr, ptr)
        self.tsv = bind('TessBaseAPIGetTsvText', ptr, ptr, integer)
        self.release = bind('TessDeleteText', None, ptr)
        self.clear = bind('TessBaseAPIClear', None, ptr)
        self.delete = bind('TessBaseAPIDelete', None, ptr)
        self.handles = {}

    def read(self, lang, mode, sizes):
        if lang not in self.handles:
            handle = self.create()
            if not handle:
                raise RuntimeError('Cannot allocate Tesseract')
            self.handles[lang] = handle
            # The worker runs in the model directory, including on Unicode paths.
            if self.init(handle, b'.', lang.encode('utf8'), 1):
                raise RuntimeError('Cannot load OCR models')
        handle = self.handles[lang]
        self.mode(handle, mode)
        rows = []
        total = sum(h*w for h,w in sizes)
        data = sys.stdin.buffer.read(total)
        if len(data) != total:
            raise EOFError
        offset = 0
        for index, (height, width) in enumerate(sizes):
            pixels = data[offset:offset+width*height]
            offset += width*height
            self.image(handle, pixels, width, height, 1, width)
            self.dpi(handle, 300)
            if self.recognize(handle, None):
                raise RuntimeError('Recognition failed')
            text = self.tsv(handle, index)
            if not text:
                raise RuntimeError('Missing OCR result')
            try:
                rows.append(ct.string_at(text))
            finally:
                self.release(text)
                self.clear(handle)
        return b''.join(rows)


if __name__ == '__main__':
    api = API(sys.argv[1])
    try:
        while header := sys.stdin.buffer.readline():
            data = api.read(*json.loads(header))
            sys.stdout.buffer.write(len(data).to_bytes(8, 'little') + data)
            sys.stdout.buffer.flush()
    finally:
        for handle in api.handles.values():
            api.delete(handle)
