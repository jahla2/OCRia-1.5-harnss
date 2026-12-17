"""Targeted digital-PDF words and original-image candidate crops; local only."""
import hashlib
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from .spatial_tables import reconstruct_page
from .source_tables import box
from .universal_layout import (tokens_from_page,reconstruct_layout,extract_lines,contains,
                               overlap,region_id,MAX_TOKENS)


def compatible(page,source):
    # PDF word/drawing coordinates are unrotated; never silently retarget them.
    return (source.rotation==0 and
            isinstance(page.get("width"),(int,float)) and isinstance(page.get("height"),(int,float)) and
            abs(source.rect.width-page["width"])<=1 and abs(source.rect.height-page["height"])<=1)


def word_evidence(source):
    return [{"text":w[4],"bbox":list(w[:4])} for w in source.get_text("words")[:15001]]


def vector_edges(drawings):
    out=[]
    for d in drawings:
        for it in d.get("items",[]):
            if it[0]=="l":
                a,b=it[1:3]
                if abs(a.x-b.x)<=1.5 and abs(a.y-b.y)>15:
                    out.append((float(a.x),min(a.y,b.y),max(a.y,b.y)))
            elif it[0]=="re":
                r=it[1]
                if r.height>15:
                    out.extend((float(x),float(r.y0),float(r.y1)) for x in (r.x0,r.x1))
    return out


def logo_candidates(source,drawings,page,folder):
    """Return labeled candidates, not claimed company-logo recognition."""
    import pymupdf as fitz
    wid,hei=source.rect.width,source.rect.height
    parts=[]
    def add(rect,kind):
        q=box({"bbox":list(rect)})
        if not q:
            return
        w,h=q[2]-q[0],q[3]-q[1]
        if (0<=q[0]<q[2]<=wid and 0<=q[1]<q[3]<=hei*.24 and
            2<=w<=wid*.36 and 1<=h<=hei*.15 and w*h<wid*hei*.05):
            parts.append((fitz.Rect(q),kind))
    for d in drawings:
        # Do not mistake standalone table rules or empty outlined fields for artwork.
        if d.get("fill") is not None or any(it[0]=="c" for it in d.get("items",[])):
            add(d["rect"],"vector")
    for meta in source.get_image_info():
        add(meta["bbox"],"raster")
    groups=[]
    for r,kind in parts[:500]:
        grown=fitz.Rect(r.x0-4,r.y0-5,r.x1+4,r.y1+5)
        hits=[i for i,(b,_) in enumerate(groups) if grown.intersects(b)]
        kinds=[kind]
        for i in reversed(hits):
            b,ks=groups.pop(i)
            r|=b;kinds.extend(ks)
        groups.append((r,kinds))
    found=[]
    from .universal_layout import row_bands
    header_words=tokens_from_page(page,word_evidence(source))
    brand_bands,_=row_bands([t for t in header_words if t["bbox"][1]<hei*.24])
    for r,kinds in groups:
        if not (12<=r.width<=wid*.36 and 12<=r.height<=hei*.17 and r.width*r.height<=wid*hei*.05):
            continue
        if "raster" not in kinds and len(kinds)<2 and not (r.height>22 and r.width>22):
            continue
        graphic=fitz.Rect(r)
        # Word lines immediately below/above and centered on the graphic
        # may form the printed wordmark/tagline. Use their real bounds.
        for group in brand_bands:
            if not group:continue
            selected=[t for t in group if t["bbox"][0]>=graphic.x0-graphic.width*.35 and t["bbox"][2]<=graphic.x1+graphic.width*.35]
            if not selected:continue
            q=fitz.Rect(min(t["bbox"][0] for t in selected),min(t["bbox"][1] for t in selected),max(t["bbox"][2] for t in selected),max(t["bbox"][3] for t in selected))
            text=" ".join(t["text"] for t in selected)
            gap=max(q.y0-r.y1,r.y0-q.y1,0)
            centered=abs((q.x0+q.x1)/2-(graphic.x0+graphic.x1)/2)<=max(4,graphic.width*.24)
            if centered and gap<=min(8,graphic.height*.4) and q.width<=1.6*graphic.width and len(text)<=65 and not any(c.isdigit() or c in "@:" for c in text):
                # Only join lines close to the original icon (bounded growth).
                expanded=r|q
                if expanded.height<=graphic.height+25 and expanded.width<=graphic.width*1.7:
                    r=expanded;kinds=list(kinds)+["wordmark_candidate"]
        found.append((r,sorted(set(kinds))))
    # Bound work: extract at most four original header graphics per document.
    folder.mkdir(parents=True,exist_ok=True)
    out=[]
    for r,kinds in sorted(found,key=lambda v:(v[0].y0,v[0].x0))[:4]:
        # Preserve observed graphic bounds, using a separate padded crop box.
        crop=fitz.Rect(max(0,r.x0-2),max(0,r.y0-2),min(wid,r.x1+2),min(hei,r.y1+2))
        digest=hashlib.sha256(str((page["page"],list(crop))).encode()).hexdigest()[:20]
        name=f"graphic-{digest}.png"
        tmp=folder/(name+".tmp")
        pix=source.get_pixmap(matrix=fitz.Matrix(3,3),clip=crop,alpha=False)
        tmp.write_bytes(pix.tobytes("png"))
        tmp.replace(folder/name)
        out.append({"id":digest,"page":page["page"],"bbox":list(r),"crop_bbox":list(crop),
                    "file":name,"source_kind":"vector_or_raster_header_graphic","source_types":sorted(set(kinds)),
                    "status":"logo_candidate","width":pix.width,"height":pix.height})
    return out


def _score(tables):
    # Prefer actual structural coverage rather than fabricated rows or
    # unconditionally accepting the candidate with the most text.
    populated=sum(bool(c["text"]) for t in tables for r in [t["header"]]+t["rows"] for c in r)
    ambiguous=sum(len(r["items"]) for t in tables for r in t["unassigned"])
    complete_rows=sum(sum(bool(c["text"]) for c in r)>=2 for t in tables for r in t["rows"])
    ruled=sum(t.get("method")=="ruled_grid" for t in tables)
    return (bool(tables),populated-2*ambiguous,-ambiguous,complete_rows,ruled)


def scan_lines(source):
    """Conservative dark straight-run detection for raster-only pages."""
    import pymupdf
    from PIL import Image
    scale=min(1.7,1400/max(source.rect.width,source.rect.height))
    pix=source.get_pixmap(matrix=pymupdf.Matrix(scale,scale),colorspace=pymupdf.csGRAY,alpha=False)
    im=Image.frombytes("L",(pix.width,pix.height),pix.samples)
    out=[]
    def runs(image,vertical):
        w,h=image.size
        data=image.load()
        minimum=max(20,int((30 if vertical else 35)*scale))
        for y in range(h):
            start=None
            for x in range(w+1):
                dark=x<w and data[x,y]<100
                if dark and start is None:start=x
                elif not dark and start is not None:
                    if x-start>=minimum:
                        a,b=start/scale,(x-1)/scale
                        z=y/scale
                        out.append((z,a,z,b) if vertical else (a,z,b,z))
                        if len(out)>3000:return
                    start=None
            if len(out)>3000:return
    runs(im,False)
    if len(out)<=3000:runs(im.transpose(Image.Transpose.TRANSPOSE),True)
    return out if len(out)<=3000 else []


_CROP_AREA_LIMIT = 1_200_000
_CROP_PIXEL_LIMIT = 15_000_000
_TILE_OVERLAP = 0.08  # 8% overlap between tiles for deduplication


def _ocr_tile(source, clip, timeout, tmp_root):
    """OCR a single bounded tile; returns word list in source coordinates."""
    import pymupdf
    crop = pymupdf.Rect(clip) & source.rect
    if crop.is_empty or crop.width < 5 or crop.height < 5:
        return []
    # Choose the highest scale that keeps pixels under the per-tile cap.
    max_scale = min(250 / 72, ((_CROP_PIXEL_LIMIT / max(crop.width * crop.height, 1)) ** 0.5))
    scale = max(max_scale, 36 / 72)  # never go below ~36 dpi
    pix = source.get_pixmap(matrix=pymupdf.Matrix(scale, scale), clip=crop, alpha=False)
    if pix.width * pix.height > _CROP_PIXEL_LIMIT:
        raise ValueError("Tile pixel limit exceeded")
    folder = Path(tmp_root)
    tile_id = hashlib.sha256(repr(list(clip)).encode()).hexdigest()[:12]
    pdf = folder / f"tile-{tile_id}.pdf"
    output = folder / f"tile-{tile_id}.json"
    with pymupdf.open() as doc:
        p = doc.new_page(width=crop.width, height=crop.height)
        p.insert_image(p.rect, stream=pix.tobytes("png"))
        doc.save(pdf)
    subprocess.run(
        [sys.executable, "-m", "backend.app.region_ocr", str(pdf), str(output)],
        timeout=max(0.1, min(timeout, 25)), check=True,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    if output.stat().st_size > 8 * 1024 * 1024:
        raise ValueError("Tile result limit")
    data = json.loads(output.read_text(encoding="utf-8"))
    if abs(data["width"] - crop.width) > 1 or abs(data["height"] - crop.height) > 1:
        raise ValueError("Tile geometry mismatch")
    words = []
    for w in data["words"][:MAX_TOKENS + 1]:
        b = box(w)
        if not b or not contains([0, 0, crop.width, crop.height], b, 1):
            raise ValueError("Invalid OCR word geometry")
        words.append({"text": w["text"], "bbox": [b[0] + crop.x0, b[1] + crop.y0, b[2] + crop.x0, b[3] + crop.y0]})
    return words


def crop_words(source, clip, timeout=20):
    """Run OCR on an original PDF crop only, with explicit coordinate mapping.

    For oversized regions the crop is split into overlapping tiles; each tile's
    word boxes are translated back to canonical page coordinates and
    deduplicated conservatively using source geometry and exact text.
    """
    import pymupdf
    crop = pymupdf.Rect(clip) & source.rect
    if crop.is_empty or crop.width < 5 or crop.height < 5:
        raise ValueError("Invalid crop")
    area = crop.width * crop.height
    with tempfile.TemporaryDirectory(prefix="ocria-region-") as tmp:
        if area <= _CROP_AREA_LIMIT:
            # Single-tile path — original behaviour preserved.
            if area * (250 / 72) ** 2 > _CROP_PIXEL_LIMIT:
                raise ValueError("Crop pixel limit")
            return _ocr_tile(source, list(crop), timeout, tmp)
        # Oversized path: split into overlapping tiles using the shorter axis.
        # Tile size chosen so each tile stays under _CROP_AREA_LIMIT.
        if crop.height >= crop.width:
            tile_h = _CROP_AREA_LIMIT / crop.width
            overlap_px = tile_h * _TILE_OVERLAP
            tops = []
            y = crop.y0
            while y < crop.y1:
                tops.append(y)
                y += tile_h - overlap_px
            tiles = [pymupdf.Rect(crop.x0, t, crop.x1, min(t + tile_h, crop.y1)) for t in tops]
        else:
            tile_w = _CROP_AREA_LIMIT / crop.height
            overlap_px = tile_w * _TILE_OVERLAP
            lefts = []
            x = crop.x0
            while x < crop.x1:
                lefts.append(x)
                x += tile_w - overlap_px
            tiles = [pymupdf.Rect(l, crop.y0, min(l + tile_w, crop.x1), crop.y1) for l in lefts]
        per_tile = max(2.0, timeout / max(len(tiles), 1))
        all_words = []
        for tile in tiles[:16]:  # hard cap: never OCR more than 16 tiles
            try:
                all_words.extend(_ocr_tile(source, list(tile), per_tile, tmp))
            except Exception:
                pass  # partial tile failure — continue; caller sees reduced coverage
        # Deduplicate overlapping words from tile seams: keep the first occurrence
        # whose bounding box significantly overlaps a word already collected.
        deduped = []
        for w in all_words:
            b = w["bbox"]
            area_w = max((b[2] - b[0]) * (b[3] - b[1]), 0.01)
            duplicate = any(
                w["text"] == kept["text"] and
                max(0, min(b[2], kept["bbox"][2]) - max(b[0], kept["bbox"][0])) *
                max(0, min(b[3], kept["bbox"][3]) - max(b[1], kept["bbox"][1])) > 0.5 * area_w
                for kept in deduped
            )
            if not duplicate:
                deduped.append(w)
        return deduped


def analyze_spatial(native,original=None,folder=None):
    """Build independent page candidates and expose a bounded live repair session.

    The callable is in-memory only; the service persists tables and diagnostics,
    never the callable or any model-supplied coordinates.
    """
    tables=[];graphics=[];diagnostics=[];regions=[];page_context={}
    doc=None
    if original is not None:
        try:
            import pymupdf
            doc=pymupdf.open(original)
        except Exception as exc:
            diagnostics.append({"stage":"pdf_open","status":"unavailable","error_code":type(exc).__name__})
    def add_region(p,b,kind,ident=None):
        rid=ident or region_id(p["page"],b)
        if not any(r["id"]==rid for r in regions):
            regions.append({"id":rid,"page":p["page"],"bbox":list(b),"kind":kind})
        return rid
    try:
        for page in native.get("pages",[]):
            n=page["page"];w=page.get("width");h=page.get("height")
            if not isinstance(w,(int,float)) or not isinstance(h,(int,float)) or w<=0 or h<=0:continue
            full=[0,0,w,h]
            native_tokens=tokens_from_page(page)
            native_lines=extract_lines(page)
            initial=reconstruct_layout(page,native_tokens,native_lines)
            # Legacy statement reconstruction remains a fallback, never the
            # prerequisite for detecting a generic table.
            if not initial:initial=reconstruct_page(page)
            best=initial;digital=[];lines=native_lines;compatible_source=False
            if doc is not None and 1<=n<=len(doc):
                try:
                    source=doc[n-1]
                    if compatible(page,source):
                        compatible_source=True
                        drawings=source.get_drawings()
                        lines=extract_lines(page,drawings)
                        words=word_evidence(source)
                        digital=tokens_from_page(page,words)
                        if not digital and not lines:
                            lines=scan_lines(source)
                        if digital:
                            candidate=reconstruct_layout(page,digital,lines,"pdf_words")
                            if not candidate:candidate=reconstruct_page(page,words,vector_edges(drawings))
                            # Digital word geometry is finer-grained; compare
                            # coverage and unresolved items on the separate path.
                            if candidate and (_score(candidate)>=_score(initial) or any(t["unassigned"] for t in initial)):
                                best=candidate
                        elif lines:
                            candidate=reconstruct_layout(page,native_tokens,lines)
                            if _score(candidate)>_score(best):best=candidate
                        diagnostics.append({"page":n,"stage":"targeted_pdf_words","status":"selected" if best is not initial else "no_improvement","word_count":len(words)})
                        if n==1 and folder is not None:
                            graphics.extend(logo_candidates(source,drawings,page,Path(folder)/"spatial_images"))
                    else:diagnostics.append({"page":n,"stage":"pdf_geometry","status":"dimension_or_rotation_mismatch"})
                except Exception as exc:
                    diagnostics.append({"page":n,"stage":"visual_reinspection","status":"deferred","error_code":type(exc).__name__})
            page_context[n]={"page":page,"native":native_tokens,"digital":digital,"lines":lines,"compatible":compatible_source}
            for t in best:
                t["region_id"]=add_region(page,t["bbox"],"detected_table",t.get("region_id"))
            tables.extend(best)
            # Failed native table regions remain tool-addressable even when
            # no candidate exists. Use the page only when block bounds are absent.
            for b in page.get("blocks") or []:
                if isinstance(b,dict) and b.get("kind") in ("table","merged_table","grid_fallback"):
                    bb=box(b)
                    if bb is None:
                        if not best:add_region(page,full,"unresolved_native_table")
                        continue
                    coverage=sum(overlap(bb,t["bbox"]) for t in best)
                    if contains(full,bb,1) and coverage<.7*(bb[2]-bb[0])*(bb[3]-bb[1]):
                        add_region(page,bb,"unresolved_native_table")
            if not best and not digital and compatible_source:
                add_region(page,full,"unresolved_page")
            diagnostics.append({"page":n,"stage":"universal_layout","status":"candidates" if best else "no_table_candidate","candidate_count":len(best)})
    finally:
        if doc is not None:doc.close()
    attempts=set()
    def repair(rid,strategy,timeout=20):
        if strategy not in ("geometry","alignment","ocr"):raise ValueError("Unknown strategy")
        r=next((r for r in regions if r["id"]==rid),None)
        if not r:raise ValueError("Unknown region")
        key=(rid,strategy)
        if key in attempts or len(attempts)>=8:return {"status":"repair_budget_reached","candidate_ids":[]}
        attempts.add(key)
        context=page_context[r["page"]];p=context["page"];clip=r["bbox"]
        start=time.monotonic()
        status="no_candidate";candidates=[]
        try:
            if strategy=="ocr":
                if not context["compatible"] or original is None or any(a[1]=="ocr" for a in attempts if a!=key):
                    status="ocr_unavailable_or_budget_reached"
                    return {"status":status,"candidate_ids":[]}
                import pymupdf
                with pymupdf.open(original) as d:
                    source=d[r["page"]-1]
                    if not compatible(p,source):raise ValueError("Geometry changed")
                    words=crop_words(source,clip,timeout)
                tokens=tokens_from_page(p,words,"region_ocr",rid)
                candidates=reconstruct_layout(p,tokens,context["lines"],"region_ocr",clip=clip)
            else:
                tokens=context["digital"] or context["native"]
                candidates=reconstruct_layout(p,tokens,context["lines"],"pdf_words" if context["digital"] else "native_text",
                                              strategy=strategy,clip=clip)
            # Replace overlapping candidates only if quality improves;
            # never replace a table outside the requested region.
            existing=[t for t in tables if t["page"]==r["page"] and contains(clip,t["bbox"],2)]
            if candidates:
                outside=[t for t in tables if t not in existing and t["page"]==r["page"]]
                def _iou(a,b):
                    inter=overlap(a,b)
                    if inter<=0:return 0.0
                    ua=(a[2]-a[0])*(a[3]-a[1])+(b[2]-b[0])*(b[3]-b[1])-inter
                    return inter/ua if ua>0 else 0.0
                candidates=[c for c in candidates if not any(_iou(c["bbox"],t["bbox"])>.25 for t in outside)]
                if not candidates:
                    status="repair_conflicts_with_existing_region"
                    return {"status":status,"candidate_ids":[]}
                if not existing or _score(candidates)>_score(existing):
                    tables[:]=[t for t in tables if t not in existing]+candidates
                    tables.sort(key=lambda t:(t["page"],t["bbox"][1],t["bbox"][0]))
                    status="reconstructed"
                else:
                    status="reconstructed_no_improvement"
                for t in candidates:add_region(p,t["bbox"],"detected_table",t["region_id"])
            ids=[t["id"] for t in tables if t["page"]==r["page"] and contains(clip,t["bbox"],2)]
            return {"status":status,"candidate_ids":ids,"region_id":rid,"strategy":strategy}
        except Exception as exc:
            status="repair_deferred"
            return {"status":status,"error_code":type(exc).__name__,"candidate_ids":[]}
        finally:
            diagnostics.append({"page":r["page"],"stage":"repair_"+strategy,"status":status,
                                "region_id":rid,"elapsed_ms":round((time.monotonic()-start)*1000,3)})
    return {"tables":tables,"logo_candidates":graphics,"diagnostics":diagnostics,"regions":regions,"repair":repair}
