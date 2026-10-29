"""Real document parsing: actual bytes -> OCR + HSBC multimodal -> typed fields.

Input remains list[str] or list[dict(filename,pdf_url)]; internal callers may
also supply path. Filename-only calls are rejected: real file content is required. Output
preserves suggested_*/documents/fields/source, with additive quality evidence.
Unavailable services yield unresolved fields, never fixed business data.
Interactive callers should use /api/parsing/runs for progress polling.
"""
from pathlib import Path

from .config import UPLOAD_DIR
from .parsing.contracts import ParseError
from .parsing.pipeline import ParsingPipeline


def parse_files(uploads:list) -> dict:
    normalized=[]
    for item in uploads:
        if isinstance(item,str):
            raise ParseError("FILE_CONTENT_REQUIRED")
        else:
            entry=dict(item)
            if "path" not in entry:
                relative=Path(entry.get("pdf_url") or "")
                if not relative.parts or relative.parts[0]!="uploads": raise ParseError("FILE_CONTENT_REQUIRED")
                path=UPLOAD_DIR.joinpath(*relative.parts[1:]).resolve()
                if not path.is_relative_to(UPLOAD_DIR.resolve()) or not path.is_file(): raise ParseError("FILE_CONTENT_REQUIRED")
                entry["path"]=str(path)
            normalized.append(entry)
    pipeline=ParsingPipeline()
    try: return pipeline.parse(normalized)
    finally: pipeline.close()
