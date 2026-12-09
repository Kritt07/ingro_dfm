"""Download official Tesseract fast language data for subsequent offline use."""
import argparse
import hashlib
import json
from pathlib import Path
from urllib.request import urlopen

MODEL_HASHES = {
    'rus': 'e16e5e036cce1d9ec2b00063cf8b54472625b9e14d893a169e2b0dedeb4df225',
    'eng': '7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2',
    'Latin': '6dbdaf8ecc6c40f025c2648bf3b3f3fbffe073e1fd2df2047fde2e2b2f020d53',
}


def main():
    """Install selected language files and record their SHA256 checksums."""
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=Path('.ocr_models'))
    args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    manifest={}
    for lang in ('rus','eng','Latin'):
        relative = f'script/{lang}' if lang == 'Latin' else lang
        url=f'https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/4.1.0/{relative}.traineddata'
        data=urlopen(url,timeout=60).read()
        if hashlib.sha256(data).hexdigest() != MODEL_HASHES[lang]:
            raise RuntimeError(f'Invalid language download: {lang}')
        temporary=args.output/f'{lang}.tmp'
        temporary.write_bytes(data)
        temporary.replace(args.output/f'{lang}.traineddata')
        manifest[lang]={'url':url,'sha256':hashlib.sha256(data).hexdigest()}
    (args.output/'manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    print(f'Offline OCR data ready: {args.output.resolve()}')


if __name__=='__main__':
    main()
