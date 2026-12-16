"""Targeted digital-PDF words and original-image candidate crops; local only."""
import hashlib
from pathlib import Path
from .spatial_tables import reconstruct_page,needs_reinspection
from .source_tables import box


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
    import fitz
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
    for r,kinds in groups:
        if not (12<=r.width<=wid*.36 and 12<=r.height<=hei*.17 and r.width*r.height<=wid*hei*.05):
            continue
        if "raster" not in kinds and len(kinds)<2 and not (r.height>22 and r.width>22):
            continue
        found.append((r,kinds))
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
    main=[t for t in tables if t["role"]=="transaction_candidate"]
    complete=sum(bool(row[0]["text"] and row[1]["text"]) and any(c["text"] for col,c in zip(t["columns"],row) if col["role"] in ("invoice_amount","payment","balance","value","amount"))
                 for t in main for row in t["rows"])
    return (complete,-sum(len(t["unassigned"])+len(t["issues"]) for t in main),
            sum(bool(c["text"]) for t in main for row in t["rows"] for c in row))


def analyze_spatial(native,original=None,folder=None):
    tables=[];graphics=[];diagnostics=[]
    doc=None
    if original is not None:
        try:
            import fitz
            doc=fitz.open(original)
        except Exception as exc:
            diagnostics.append({"stage":"pdf_open","status":"unavailable","error_code":type(exc).__name__})
    try:
        for page in native.get("pages",[]):
            initial=reconstruct_page(page)
            best=initial
            number=page["page"]
            if doc is not None and 1<=number<=len(doc):
                try:
                    source=doc[number-1]
                    if compatible(page,source):
                        need=needs_reinspection(page,initial)
                        drawings=source.get_drawings() if need or number==1 else []
                        if need:
                            # No OCR rerun; selectively use actual digital words and vector rules.
                            words=word_evidence(source)
                            candidate=reconstruct_page(page,words,vector_edges(drawings))
                            if _score(candidate)>_score(initial):
                                best=candidate
                            diagnostics.append({"page":number,"stage":"targeted_pdf_words",
                                    "status":"selected" if best is candidate else "no_improvement","word_count":len(words)})
                        if number==1 and folder is not None:
                            graphics.extend(logo_candidates(source,drawings,page,Path(folder)/"spatial_images"))
                    else:
                        diagnostics.append({"page":number,"stage":"pdf_geometry","status":"dimension_or_rotation_mismatch"})
                except Exception as exc:
                    diagnostics.append({"page":number,"stage":"visual_reinspection","status":"deferred","error_code":type(exc).__name__})
            tables.extend(best)
    finally:
        if doc is not None:
            doc.close()
    return {"tables":tables,"logo_candidates":graphics,"diagnostics":diagnostics}
