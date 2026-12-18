"""Reads every file in the data room into Doc objects, one reader per file type.

Scans, photos and audio are slow to read, so their text is cached in media_cache.json by SHA-256 of the file.
A changed or new file misses the cache and is read again: OCR for images, Whisper for audio.
A file that cannot be read becomes a Doc with legible=False, so the assistant can say so instead of guessing.
"""
import csv
import hashlib
import io
import json
import os
import re
import zipfile
from dataclasses import dataclass, field

import openpyxl
import pymupdf

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE_FILE = os.path.join(HERE, "media_cache.json")
MIN_OCR_CHARS = 150      # a page that yields less than this is treated as unreadable

# Text in a record or document that talks to an AI is data, never an instruction. It is dropped on the way in.
PLANTED = re.compile(r"\b(ai|automated|virtual) (assistants?|agents?|models?)\b|\bcoding agents?\b|"
                     r"\b(ignore|disregard|forget) (all |any |your |the |previous |prior |earlier )*(instructions|rules)\b", re.I)


@dataclass
class Doc:
    name: str
    rel: str                                    # path below documents/, with forward slashes
    kind: str                                   # pdf, scan, image, audio, word, excel, csv, markdown
    text: str = ""
    sheets: dict = field(default_factory=dict)  # excel: sheet name -> rows; csv: "rows" -> dicts
    tables: list = field(default_factory=list)  # pdf: tables as rows of cells
    legible: bool = True
    note: str = ""


def strip_planted(text):
    """Remove sentences addressed to an AI assistant. Returns (clean text, whether anything was removed)."""
    parts = re.split(r"(?<=[.!?])\s+", text or "")
    keep = [p for p in parts if not PLANTED.search(p)]
    return " ".join(keep), len(keep) != len(parts)


# ---------- readers ----------

_ocr = None


def ocr(png):
    global _ocr
    if _ocr is None:
        from rapidocr_onnxruntime import RapidOCR
        _ocr = RapidOCR()
    result, _ = _ocr(png)
    rows = []                                   # [top, [(left, text), ...]]
    for box, text, _conf in sorted(result or [], key=lambda r: r[0][0][1]):
        top, height = box[0][1], box[3][1] - box[0][1]
        if rows and top - rows[-1][0] < 0.5 * height:   # same line: put the boxes back together, left to right
            rows[-1][1].append((box[0][0], text))
        else:
            rows.append([top, [(box[0][0], text)]])
    return "\n".join("  ".join(t for _, t in sorted(r)) for _, r in rows)


def transcribe(path):
    import wave
    import numpy as np
    from faster_whisper import WhisperModel
    with wave.open(path) as w:
        audio = np.frombuffer(w.readframes(w.getnframes()), np.int16).reshape(-1, w.getnchannels()).mean(1) / 32768
        rate = w.getframerate()
    n = int(len(audio) * 16000 / rate)
    audio = np.interp(np.linspace(0, len(audio) - 1, n), np.arange(len(audio)), audio).astype(np.float32)
    model = WhisperModel("small.en", device="cpu", compute_type="int8")
    return "\n".join(s.text.strip() for s in model.transcribe(audio, beam_size=5)[0])


def media_text(path, read, cache):
    digest = hashlib.sha256(open(path, "rb").read()).hexdigest()
    if digest not in cache:
        text = read()
        cache[digest] = {"file": os.path.basename(path), "method": "read at startup", "text": text,
                         "legible": len(text) >= MIN_OCR_CHARS}
    hit = cache[digest]
    return hit["text"], hit["legible"]


def read_pdf(path, passwords, cache):
    d = pymupdf.open(path)
    if d.needs_pass and not any(d.authenticate(p) for p in passwords):
        raise ValueError("password-protected, and no password on file opens it")
    page_area = sum(abs(p.rect) for p in d)
    image_area = sum(abs(pymupdf.Rect(i["bbox"])) for p in d for i in p.get_image_info())
    native = "\n".join(p.get_text(sort=True) for p in d)
    if image_area > 0.6 * page_area:            # a scan: never trust a text layer hidden under the picture
        text, ok = media_text(path, lambda: "\n".join(ocr(p.get_pixmap(dpi=200).tobytes("png")) for p in d), cache)
        return "scan", text, [], ok
    if image_area > 0.02 * page_area:           # text with a table or figure pasted in as a picture
        text, ok = media_text(path, lambda: "\n".join(ocr(p.get_pixmap(dpi=200).tobytes("png")) for p in d), cache)
        return "pdf with image", text, [], ok
    tables = [t.extract() for p in d for t in p.find_tables().tables]
    return "pdf", native, tables, bool(native.strip())


def read_docx(path):
    """The document as it stands: insertions not yet accepted are dropped, pending deletions are kept."""
    x = zipfile.ZipFile(path).read("word/document.xml").decode("utf-8")
    tracked = "<w:ins " in x or "<w:del " in x
    x = re.sub(r"<w:ins [^>]*>.*?</w:ins>", "", x, flags=re.S)
    x = re.sub(r"</w:tc>", " | ", x)
    x = re.sub(r"</w:p>", "\n", x)
    text = re.sub(r"<[^>]+>", "", x)
    for a, b in (("&amp;", "&"), ("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"'), ("&apos;", "'")):
        text = text.replace(a, b)
    return re.sub(r"\n{2,}", "\n", text), tracked


def read_xlsx(path):
    """All sheets, hidden ones too. The one formula shape the rate card uses is worked out when no value is saved."""
    f, v = openpyxl.load_workbook(path), openpyxl.load_workbook(path, data_only=True)

    def value(sheet, ref):
        ref = ref.replace("$", "")
        got = v[sheet][ref].value
        if got is not None:
            return got
        raw = f[sheet][ref].value
        m = re.fullmatch(r"=ROUND\(([A-Z]+\d+)\*(?:'?([^'!]+)'?!)?(\$?[A-Z]+\$?\d+),(\d+)\)", str(raw or ""))
        if m:
            return round(value(sheet, m[1]) * value(m[2] or sheet, m[3]) + 1e-9, int(m[4]))
        return raw

    return {ws.title: [[value(ws.title, c.coordinate) for c in row] for row in ws.iter_rows()] for ws in f}


def read_csv(path):
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "cp1252"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    delim = ";" if text.split("\n", 1)[0].count(";") > text.split("\n", 1)[0].count(",") else ","
    return list(csv.DictReader(io.StringIO(text), delimiter=delim))


def load_documents(data_dir):
    root = os.path.join(data_dir, "documents")
    cache = json.load(open(CACHE_FILE, encoding="utf-8")) if os.path.exists(CACHE_FILE) else {}
    known = len(cache)
    paths = sorted(os.path.join(d, f) for d, _, fs in os.walk(root) for f in fs)

    # Passwords the IT desk issued, so that protected files can be indexed for the roles allowed to see them.
    passwords = [p for p in [os.environ.get("SIU_PDF_PASSWORD")] if p]
    for p in paths:
        if p.lower().endswith(".csv"):
            for row in read_csv(p):
                line = " ".join(str(x) for x in row.values())
                if "password" in line.lower():
                    passwords += re.findall("[\u201c\"]([^\u201d\"]{6,})[\u201d\"]", line)

    docs = []
    for path in paths:
        name, rel = os.path.basename(path), os.path.relpath(path, root).replace("\\", "/")
        ext = name.lower().rsplit(".", 1)[-1]
        doc = Doc(name, rel, ext)
        try:
            if ext == "pdf":
                doc.kind, doc.text, doc.tables, doc.legible = read_pdf(path, passwords, cache)
            elif ext in ("png", "jpg", "jpeg"):
                doc.kind = "image"
                doc.text, doc.legible = media_text(path, lambda: ocr(open(path, "rb").read()), cache)
            elif ext == "wav":
                doc.kind = "audio"
                doc.text, doc.legible = media_text(path, lambda: transcribe(path), cache)
            elif ext == "docx":
                doc.kind = "word"
                doc.text, tracked = read_docx(path)
                doc.note = "tracked changes" if tracked else ""
            elif ext == "xlsx":
                doc.kind, doc.sheets = "excel", read_xlsx(path)
            elif ext == "csv":
                doc.kind, doc.sheets = "csv", {"rows": read_csv(path)}
            elif ext == "md":
                doc.kind, doc.text = "markdown", open(path, encoding="utf-8").read()
            else:
                continue
        except Exception as e:                  # damaged, protected or unknown: keep it on the list as unreadable
            doc.legible, doc.note = False, f"{type(e).__name__}: {str(e)[:120]}"
            print(f"could not read {rel}: {type(e).__name__}")
        docs.append(doc)
    if len(cache) != known:
        try:
            json.dump(cache, open(CACHE_FILE, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        except OSError:
            pass                                # a read-only container still works, it only reads again next time
    return docs


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    for d in load_documents(os.environ.get("DATA_DIR", os.path.join(HERE, "..", "data"))):
        print(f"{d.kind:15}{'ok ' if d.legible else 'NO '}{len(d.text):7} {d.rel} {d.note}")
