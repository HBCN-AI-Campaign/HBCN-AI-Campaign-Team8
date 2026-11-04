"""PDF page routing and rendering; never decide OCR eligibility per whole document."""
from io import BytesIO
from pathlib import Path
from contextlib import ExitStack
import math
from threading import RLock

from .config import ParserSettings
from .contracts import Block, Page, ParseError

# PDFium calls in this module share a mutex: its native library is not thread-safe.
PDFIUM_LOCK = RLock()


def render_selected_pages(path, numbers, cfg):
    """Render only requested original pages; return per-page technical gaps, no OCR."""
    import pypdfium2 as pdfium
    pages, issues = [], []
    with PDFIUM_LOCK, pdfium.PdfDocument(path) as pdf:
        for number in sorted(set(numbers)):
            if type(number) is not int or not 1 <= number <= len(pdf):
                issues.append(dict(page=number,code='VISUAL_SOURCE_PAGE_OUT_OF_RANGE'))
                continue
            try:
                handle = pdf[number-1]
                try:
                    width,height = handle.get_size()
                    if not all(math.isfinite(v) and v > 0 for v in (width,height)):
                        raise ParseError('INVALID_PAGE_SIZE')
                    if width*height*cfg.render_scale**2 > cfg.max_pixels:
                        raise ParseError('IMAGE_TOO_LARGE')
                    bitmap = handle.render(scale=cfg.render_scale)
                    try:
                        image=bitmap.to_pil(); buffer=BytesIO()
                        image.save(buffer,format='PNG')
                        pages.append(Page(number,image.width,image.height,buffer.getvalue(),needs_ocr=False))
                    finally:bitmap.close()
                finally:handle.close()
            except Exception as exc:
                issues.append(dict(page=number,code='VISUAL_SOURCE_PAGE_FAILED',exception_type=type(exc).__name__))
    return pages,issues


def prepare(path: Path, cfg: ParserSettings) -> list[Page]:
    from PIL import Image
    if path.stat().st_size > cfg.max_file_bytes:
        raise ParseError("FILE_TOO_LARGE")
    if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
        try:
            with Image.open(path) as im:
                if im.width * im.height > cfg.max_pixels:
                    raise ParseError("IMAGE_TOO_LARGE")
                buf = BytesIO()
                im.convert("RGB").save(buf, format="PNG")
                return [Page(1, im.width, im.height, buf.getvalue())]
        except ParseError:
            raise
        except Exception:
            raise ParseError("INVALID_IMAGE") from None
    if path.suffix.lower() != ".pdf":
        raise ParseError("UNSUPPORTED_FILE_USE_PDF")
    import pypdfium2 as pdfium
    try:
        result = []
        with ExitStack() as resources:
            resources.enter_context(PDFIUM_LOCK)
            render = resources.enter_context(pdfium.PdfDocument(path))
            if not 0 < len(render) <= cfg.max_pages:
                raise ParseError("PAGE_LIMIT")
            # The native text layer is optional. A broken text parser must not
            # prevent the independent renderer from supplying real page images.
            try:
                import pdfplumber
                pdf = resources.enter_context(pdfplumber.open(path))
                native_pages = pdf.pages
            except Exception:
                native_pages = None
            for n in range(1, len(render) + 1):
                needs_ocr = True
                native_blocks = []
                native_failed = False
                try:
                    if native_pages is None:
                        raise ValueError("TEXT_LAYER_UNAVAILABLE")
                    native = native_pages[n-1]
                    words = native.extract_words() or []
                    text = " ".join(w["text"] for w in words)
                    # Large image plus sparse native overlay must still use OCR.
                    image_area = sum(abs(i["x1"]-i["x0"])*abs(i["bottom"]-i["top"]) for i in native.images)
                    needs_ocr = len(text.strip()) < 40 or image_area > native.width*native.height*0.45
                    if not needs_ocr:
                        native_blocks = [Block(f"p{n}b{i}",w["text"],
                            [w["x0"]/native.width,w["top"]/native.height,w["x1"]/native.width,w["bottom"]/native.height],
                            1.0,"pdf_text") for i,w in enumerate(words)]
                except Exception:
                    needs_ocr, native_blocks, native_failed = True, [], True
                page_handle = render[n-1]
                try:
                    width, height = page_handle.get_size()
                    if not all(math.isfinite(v) and v > 0 for v in (width, height)):
                        raise ParseError("INVALID_PAGE_SIZE")
                    if width*height*cfg.render_scale**2 > cfg.max_pixels:
                        raise ParseError("IMAGE_TOO_LARGE")
                    bitmap = page_handle.render(scale=cfg.render_scale)
                    try:
                        im = bitmap.to_pil()
                        buf = BytesIO(); im.save(buf, format="PNG")
                        page = Page(n, im.width, im.height, buf.getvalue(), needs_ocr=needs_ocr)
                    finally:
                        bitmap.close()
                finally:
                    page_handle.close()
                page.blocks = native_blocks
                if native_failed:
                    page.errors.append("PDF_TEXT_EXTRACTION_FAILED")
                result.append(page)
        return result
    except ParseError:
        raise
    except Exception:
        raise ParseError("INVALID_OR_ENCRYPTED_PDF") from None
