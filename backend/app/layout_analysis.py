"""Reading order detection (LayoutLMv3) + normalized bbox JSON for agent context.

LayoutLMv3 is an optional dependency. If not installed, normalize_for_agent falls
back to y-then-x sort silently — the agent still receives all items with bboxes.
"""
import logging

log = logging.getLogger("ocria.layout")

# Module-level singleton — load once per worker process.
_layoutreader_model = None


def _get_layoutreader():
    global _layoutreader_model
    if _layoutreader_model is None:
        from transformers import LayoutLMv3ForTokenClassification
        log.info("[layout] Loading LayoutLMv3 reading-order model (hantian/layoutreader)…")
        _layoutreader_model = LayoutLMv3ForTokenClassification.from_pretrained(
            "hantian/layoutreader"
        )
        log.info("[layout] LayoutLMv3 loaded.")
    return _layoutreader_model


def detect_reading_order(items: list, page_width: float, page_height: float) -> list:
    """Return items reordered by LayoutLMv3 reading order.

    Each item must have a "bbox" key ([x1,y1,x2,y2]).
    Falls back to y-then-x sort on any error.
    """
    if not items or page_width <= 0 or page_height <= 0:
        return items

    try:
        from layoutreader.v3.helpers import prepare_inputs, boxes2inputs, parse_logits

        boxes = []
        for item in items:
            b = item.get("bbox")
            if b and len(b) == 4:
                boxes.append([
                    max(0, min(1000, int((b[0] / page_width)  * 1000))),
                    max(0, min(1000, int((b[1] / page_height) * 1000))),
                    max(0, min(1000, int((b[2] / page_width)  * 1000))),
                    max(0, min(1000, int((b[3] / page_height) * 1000))),
                ])
            else:
                boxes.append([0, 0, 0, 0])

        model = _get_layoutreader()
        inputs = boxes2inputs(boxes)
        inputs = prepare_inputs(inputs, model)
        logits = model(**inputs).logits.cpu().squeeze(0)
        order = parse_logits(logits, len(boxes))   # position index per item

        indexed = list(enumerate(items))
        indexed.sort(key=lambda x: order[x[0]])
        reordered = [item for _, item in indexed]
        log.debug("[layout] Reading order applied to %d items.", len(items))
        return reordered

    except ImportError:
        log.debug("[layout] layoutreader/transformers not installed — using y-sort fallback.")
    except Exception as exc:
        log.warning("[layout] Reading order failed (%s) — using y-sort fallback.", exc)

    # Fallback: top-to-bottom, left-to-right
    return sorted(items, key=lambda x: (x["bbox"][1], x["bbox"][0]) if x.get("bbox") else (0, 0))


def normalize_for_agent(native: dict, apply_reading_order: bool = True) -> dict:
    """Convert native OCR JSON → flat reading-order-sorted bbox item list.

    This is the normalized representation sent to the LLM as document context.
    No semantic filtering, no classification — purely structural.

    Returns:
        {
            "pages": [{"page": n, "width": w, "height": h}, ...],
            "items": [{"id": "p1:text:0", "text": "...", "bbox": [...], "page": 1, "kind": "text"}, ...]
        }
    """
    page_meta = []
    all_items = []

    for page in native.get("pages", []):
        n = page["page"]
        w = float(page.get("width") or 0)
        h = float(page.get("height") or 0)
        page_meta.append({"page": n, "width": w or None, "height": h or None})

        page_items = []
        for i, item in enumerate(page.get("text_items") or []):
            if not isinstance(item, dict):
                continue
            text = str(item.get("text") or "").strip()
            if not text:
                continue

            # Normalise bbox to [x1,y1,x2,y2]
            b = item.get("bbox")
            if not b:
                if all(k in item for k in ("x", "y", "width", "height")):
                    try:
                        x, y = float(item["x"]), float(item["y"])
                        bw, bh = float(item["width"]), float(item["height"])
                        b = [x, y, x + bw, y + bh]
                    except (TypeError, ValueError):
                        b = None

            page_items.append({
                "id": f"p{n}:text:{i}",
                "text": text,
                "bbox": b,
                "page": n,
                "kind": "text",
            })

        # Apply LayoutLMv3 reading order (or y-sort fallback)
        if apply_reading_order and page_items and w > 0 and h > 0:
            page_items = detect_reading_order(page_items, w, h)
        else:
            page_items.sort(
                key=lambda x: (x["bbox"][1], x["bbox"][0]) if x.get("bbox") else (0, 0)
            )

        all_items.extend(page_items)

    log.debug("[layout] normalize_for_agent: %d pages, %d items.", len(page_meta), len(all_items))
    return {"pages": page_meta, "items": all_items}
