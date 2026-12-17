"""Render a bbox region from a PDF page to a base64-encoded PNG for vision LLM input."""
import base64
import math


# Max pixel area sent to vision LLM — keep under 2 MP to stay within API limits.
_MAX_PIXELS = 1_500_000
_TARGET_DPI = 150  # 150 dpi = good readability, modest size


def crop_region_b64(pdf_path: str, page: int, bbox: list, dpi: int = _TARGET_DPI) -> str:
    """
    Render `bbox` ([x1,y1,x2,y2] in PDF points) from `page` (1-based) of `pdf_path`.
    Returns base64-encoded PNG string suitable for DeepSeek vision API.
    Raises ValueError on bad input.
    """
    import pymupdf

    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        raise ValueError("bbox must be [x1,y1,x2,y2]")
    x1, y1, x2, y2 = (float(v) for v in bbox)
    if x2 <= x1 or y2 <= y1:
        raise ValueError("bbox has zero or negative area")

    with pymupdf.open(pdf_path) as doc:
        if page < 1 or page > doc.page_count:
            raise ValueError(f"Page {page} out of range (1–{doc.page_count})")
        pdf_page = doc[page - 1]  # 0-based index

        clip = pymupdf.Rect(x1, y1, x2, y2) & pdf_page.rect
        if clip.is_empty or clip.width < 4 or clip.height < 4:
            raise ValueError("Clipped region is empty or too small")

        scale = dpi / 72.0
        # Cap scale so we don't exceed pixel budget
        max_scale = math.sqrt(_MAX_PIXELS / max(clip.width * clip.height, 1))
        scale = min(scale, max_scale)
        scale = max(scale, 36 / 72)  # floor at 36 dpi

        pix = pdf_page.get_pixmap(
            matrix=pymupdf.Matrix(scale, scale),
            clip=clip,
            alpha=False,
        )
        png_bytes = pix.tobytes("png")

    return base64.b64encode(png_bytes).decode("ascii")
