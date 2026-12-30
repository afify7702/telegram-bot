#!/usr/bin/env python3
"""RapidOCR Arabic runner (run under venv-ocr). Args: image paths.
Prints JSON list of OCR texts (logical order, low-confidence dropped)."""
import json
import sys


def main(paths):
    from rapidocr import RapidOCR
    from rapidocr.utils.typings import LangDet, LangRec, ModelType, OCRVersion
    engine = RapidOCR(params={
        "Det.lang_type": LangDet.CH,
        "Rec.lang_type": LangRec.ARABIC,
        "Rec.ocr_version": OCRVersion.PPOCRV4,
        "Rec.model_type": ModelType.MOBILE,
    })
    out = []
    for path in paths:
        try:
            result = engine(path)
            lines = []
            if result and result.txts:
                for txt, score in zip(result.txts, result.scores or []):
                    if score >= 0.55 and len(txt.strip()) > 1:
                        # RapidOCR returns Arabic in visual order;
                        # reversing restores logical reading order
                        lines.append(txt.strip()[::-1])
            out.append(" ".join(lines))
        except Exception:
            out.append("")
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv[1:])
