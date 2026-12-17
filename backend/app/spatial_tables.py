"""Derived, evidence-backed table geometry. Never modify native or canonical data."""
import re
from datetime import date
from statistics import median
from intelligence.semantic import label,clean
from .source_tables import box,raw

# VALUE is a printed value, not automatically a running balance.
MONEY={"invoice_amount","payment","balance","value","amount"}
DATE=re.compile(r"^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2}|\d{4})$")
AMOUNT=re.compile(r"^\(?[-+]?\$?\s*(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d{2})\)?$",re.ASCII)


def role(text):
    return "value" if clean(text).casefold()=="value" else label(text)


def date_like(text):
    t=clean(text)
    m=DATE.fullmatch(t)
    if m:
        a,b,y=map(int,m.groups())
        # This checks the shape/calendar only. No locale or century is selected.
        y=y if len(m.group(3))==4 else 2000+y
        for d,mo in ((a,b),(b,a)):
            try:
                date(y,mo,d)
                return True
            except ValueError:
                pass
        return False
    from .metadata import iso
    return iso(t) is not None


def union(items):
    bs=[i["bbox"] for i in items]
    return [min(b[0] for b in bs),min(b[1] for b in bs),
            max(b[2] for b in bs),max(b[3] for b in bs)]


def tokens(page,words=None):
    out=[]
    key="pdf_word_index" if words is not None else "text_item_index"
    for i,obj in enumerate(words if words is not None else page.get("text_items") or []):
        b=box(obj)
        text=raw(obj)
        if b and text.strip():
            out.append({"text":text,"bbox":b,"source":{"page":page["page"],key:i},
                        "evidence_id":f"p{page['page']}:{'pdf_word' if words is not None else 'text'}:{i}"})
    return out


def cy(t):
    b=t["bbox"]
    return (b[1]+b[3])/2


def cell(parts):
    if not parts:
        return {"text":"","bbox":None,"source":None,"colspan":1,"rowspan":1,"geometry_status":"empty"}
    parts=sorted(parts,key=lambda p:p["bbox"][0])
    src=parts[0]["source"].copy()
    if len(parts)>1:
        key=next(k for k in src if k!="page")
        src[key.replace("_index","_indices")]=[p["source"][key] for p in parts]
        src.pop(key)
    return {"text":" ".join(p["text"] for p in parts),"bbox":union(parts),"source":src,
            "colspan":1,"rowspan":1,
            "geometry_status":"source_item" if len(parts)==1 else "fragment_union",
            "evidence":[{"id":p["evidence_id"],"text":p["text"],"bbox":p["bbox"],"source":p["source"]} for p in parts]}


def bands(items):
    if not items:
        return []
    h=median(t["bbox"][3]-t["bbox"][1] for t in items)
    out=[]
    # An abnormally tall span must not force two body lines together.
    for t in sorted(items,key=lambda v:(cy(v),v["bbox"][0])):
        if not out or abs(cy(t)-median(cy(v) for v in out[-1]))>max(1.5,min(4,h*.5)):
            out.append([t])
        else:
            out[-1].append(t)
    return [sorted(g,key=lambda v:v["bbox"][0]) for g in out]


def merge_stacked_header_tokens(group):
    """Merge vertically-stacked tokens that share the same column x-zone.

    When a printed column header spans two visual lines (e.g. "Our" on one
    line and "Reference" directly below it), row_bands() places them in
    separate bands and headings() never sees them together.  This pre-pass
    detects that pattern and joins the tokens into one synthetic token so
    headings() can recognise the full phrase.

    Two tokens are merged when:
      - Their x-centers are within half the width of the wider token
        (same column zone, not separate columns).
      - The lower token's top edge is at or below the upper token's bottom
        edge (genuinely on the next line, not same-line overlap).
      - Neither token already has a recognised role on its own (single-word
        roles like "Date" are left alone; they don't need stacking).
      - Merged text has a recognised role; otherwise the tokens stay separate.

    Returns a new list with stacked pairs replaced by synthetic merged tokens.
    Original evidence lists are preserved in full for bbox linking.
    """
    if len(group) < 2:
        return group
    heights = [t["bbox"][3] - t["bbox"][1] for t in group]
    h = median(heights) if heights else 1.0
    # Maximum horizontal centre offset to treat two tokens as "same column".
    COL_TOL = max(8.0, h * 1.5)
    used = [False] * len(group)
    out = []
    for i, top in enumerate(group):
        if used[i]:
            continue
        cx_top = (top["bbox"][0] + top["bbox"][2]) / 2.0
        # Already a recognised single-word role → keep as-is; no stacking needed.
        if role(top["text"]):
            out.append(top)
            continue
        merged = False
        for j in range(i + 1, len(group)):
            if used[j]:
                continue
            bot = group[j]
            cx_bot = (bot["bbox"][0] + bot["bbox"][2]) / 2.0
            # Must be on a lower line, not same band.
            if bot["bbox"][1] < top["bbox"][3] - 2:
                continue
            # Must share the same column x-zone.
            if abs(cx_top - cx_bot) > COL_TOL:
                continue
            combined_text = top["text"] + " " + bot["text"]
            if not role(combined_text):
                continue
            # Build synthetic merged token; carry evidence from both sources.
            top_ev = top.get("evidence", [{"id": top.get("evidence_id", top["bbox"]),
                                           "text": top["text"], "bbox": top["bbox"],
                                           "source": top.get("source", {})}])
            bot_ev = bot.get("evidence", [{"id": bot.get("evidence_id", bot["bbox"]),
                                           "text": bot["text"], "bbox": bot["bbox"],
                                           "source": bot.get("source", {})}])
            merged_bbox = [
                min(top["bbox"][0], bot["bbox"][0]),
                top["bbox"][1],
                max(top["bbox"][2], bot["bbox"][2]),
                bot["bbox"][3],
            ]
            synthetic = {
                "text": combined_text,
                "bbox": merged_bbox,
                "source": {"page": top.get("source", {}).get("page"),
                           "stacked_merge": True},
                "evidence_id": top.get("evidence_id", ""),
                "evidence": top_ev + bot_ev,
                "geometry_status": "stacked_merge",
            }
            out.append(synthetic)
            used[j] = True
            merged = True
            break
        if not merged:
            out.append(top)
    return out


def headings(group):
    """Recognize multi-word printed headers only from adjacent observed tokens.

    Calls merge_stacked_header_tokens first so that vertically-stacked header
    words (e.g. "Our" / "Reference" printed on two lines inside one column
    header cell) are treated as a single phrase before role matching.
    """
    group = merge_stacked_header_tokens(group)
    out=[]
    k=0
    while k<len(group):
        found=None
        # Prefer a longer recognized phrase (e.g. Invoice Amount).
        for n in (3,2,1):
            parts=group[k:k+n]
            if len(parts)!=n:
                continue
            if any(b["bbox"][0]-a["bbox"][2]>max(5,(a["bbox"][3]-a["bbox"][1])*1.2)
                   for a,b in zip(parts,parts[1:])):
                continue
            r=role(" ".join(p["text"] for p in parts))
            if r:
                found=(r,cell(parts),n)
                break
        if found:
            out.append(found[:2])
            k+=found[2]
        else:
            k+=1
    return out


def separators(page,vertical_edges):
    """Only accept observed vertical rules, not invented line locations."""
    edges=list(vertical_edges or [])
    for line in (page.get("vector_graphics") or {}).get("lines") or []:
        if not isinstance(line,dict):
            continue
        try:
            x1,y1,x2,y2=(float(line[k]) for k in ("x1","y1","x2","y2"))
            if abs(x1-x2)<1.5 and abs(y2-y1)>15:
                edges.append((x1,min(y1,y2),max(y1,y2)))
        except (KeyError,TypeError,ValueError):
            continue
    return edges


def boundary(lo,hi,y,edges,default):
    candidates=[x for x,a,b in edges if lo<=x<=hi and a<=y+8 and b>=y+15]
    return min(candidates,key=lambda x:abs(x-default)) if candidates else default


def column_bounds(h,others,width,y,edges):
    b=[c["bbox"] for _,c in h]
    if any(a[2]>z[0] for a,z in zip(b,b[1:])):
        return None
    left=max(0,b[0][0]-max(5,(b[0][2]-b[0][0])*.3))
    left=boundary(max(0,b[0][0]-35),b[0][0],y,edges,left)
    cuts=[left]
    for a,z in zip(b,b[1:]):
        midpoint=(a[2]+z[0])/2
        cuts.append(boundary(a[2],z[0],y,edges,midpoint))
    nxt=others[0][1]["bbox"][0] if others else width
    # Never let an adjacent remittance header expand the transaction region.
    if others and nxt<=b[-1][2]:
        return None
    default=min(nxt,width,b[-1][2]+max(12,(b[-1][2]-b[-1][0])*.7))
    if others:
        default=(b[-1][2]+nxt)/2
    right=boundary(b[-1][2],min(nxt,width,b[-1][2]+75),y,edges,default)
    cuts.append(right)
    return cuts if all(a<b for a,b in zip(cuts,cuts[1:])) else None


def column(t,cuts):
    b=t["bbox"]
    choices=[j for j,(l,r) in enumerate(zip(cuts,cuts[1:]))
             if b[0]>=l-1 and b[2]<=r+1 and (b[0]+b[2])/2>=l and (b[0]+b[2])/2<r]
    return choices[0] if len(choices)==1 else None


def assign(group,roles,cuts):
    buckets=[[] for _ in roles]
    unassigned=[]
    for t in group:
        b=t["bbox"]
        if b[2]<=cuts[0] or b[0]>=cuts[-1]:
            continue
        j=column(t,cuts)
        if j is None:
            unassigned.append(t)
        else:
            buckets[j].append(t)
    result=[]
    for r,parts in zip(roles,buckets):
        joined=cell(parts)
        overlap=any(a["bbox"][2]>b["bbox"][0]+1 for a,b in zip(parts,parts[1:]))
        # Multiple independent numbers in a cell are not a single monetary value.
        invalid=(r in MONEY and bool(parts) and (not AMOUNT.fullmatch(clean(joined["text"])) or
                 sum(bool(AMOUNT.fullmatch(clean(p["text"]))) for p in parts)>1))
        invalid=invalid or (r=="date" and bool(parts) and not date_like(joined["text"]))
        if invalid or overlap:
            unassigned.extend(parts)
            result.append(cell([]))
        else:
            result.append(joined)
    return result,[cell([t]) for t in unassigned]


def reconstruct_page(page,words=None,vertical_edges=None):
    width=page.get("width")
    if not isinstance(width,(int,float)) or width<=0:
        return []
    items=tokens(page,words)
    if len(items)>15000:
        return []
    all_bands=bands(items)
    edges=separators(page,vertical_edges)
    tables=[]
    occupied_until=-1
    for i,group in enumerate(all_bands):
        if i<=occupied_until:
            continue
        h=headings(group)
        start=next((k for k,(r,_) in enumerate(h) if r=="date"),None)
        if start is None:
            continue
        h=h[start:]
        main=[]
        seen=set()
        for r,c in h:
            if r in seen:
                break
            main.append((r,c))
            seen.add(r)
            if r in ("value","balance"):
                break
        if not {"date","activity","reference"}.issubset(seen) or not seen&{"invoice_amount","payment"} or not seen&{"value","balance"}:
            continue
        others=h[len(main):]
        y=median(cy(c) for _,c in main)
        cuts=column_bounds(main,others,width,y,edges)
        if cuts is None:
            continue
        roles=[r for r,_ in main]
        anchors=[]
        malformed=[]
        for j,body in enumerate(all_bands[i+1:],i+1):
            d=[t for t in body if t["bbox"][0]>=cuts[0]-1 and t["bbox"][0]<cuts[1]]
            text=" ".join(t["text"] for t in d)
            if d and date_like(text) and all(column(t,cuts)==0 for t in d):
                anchors.append(j)
            elif d and re.search(r"\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}",text):
                # A merged date span may hide one or more rows; don't treat it
                # as a footer or silently discard the source evidence.
                malformed.append(j)
            elif d and anchors:
                # A new non-date label in the first column ends this table.
                break
        if not anchors:
            continue
        gaps=[cy(all_bands[b][0])-cy(all_bands[a][0]) for a,b in zip(anchors,anchors[1:])]
        if len(gaps)>=2:
            step=median(gaps)
            for k,gap in enumerate(gaps):
                if gap>max(20,step*2.5):
                    anchors=anchors[:k+1]
                    break
        rows=[]
        ambiguous=[]
        for j in anchors:
            row,extra=assign(all_bands[j],roles,cuts)
            if not row[1]["text"] or not any(c["text"] for r,c in zip(roles,row) if r in MONEY):
                # Keep a visibly incomplete row, never fabricate absent fields.
                extra=extra or []
            rows.append(row)
            if extra:
                ambiguous.append({"row_index":len(rows)-1,"items":extra})
        # Text between known row anchors may be a skipped/misaligned transaction.
        for j in sorted(set(range(anchors[0],anchors[-1]+1)) | set(malformed)):
            if j not in anchors:
                extra=[cell([t]) for t in all_bands[j] if t["bbox"][2]>cuts[0] and t["bbox"][0]<cuts[-1]]
                if extra:
                    ambiguous.append({"row_index":max(0,sum(a<j for a in anchors)-1),"items":extra})
        issues=[]
        if ambiguous:
            issues.append("ambiguous_source_items")
        if malformed:
            issues.append("unresolved_date_span")
        if any(not row[0]["text"] or not row[1]["text"] or not any(c["text"] for r,c in zip(roles,row) if r in MONEY) for row in rows):
            issues.append("incomplete_row")
        if len(rows)<2:
            issues.append("limited_row_evidence")
        ident=f"p{page['page']}:spatial:{i}"
        header=[c for _,c in main]
        table={"id":ident,"page":page["page"],"kind":"reconstructed_table","role":"transaction_candidate",
               "header":header,"rows":rows,"columns":[{"role":r,"left":cuts[k],"right":cuts[k+1]} for k,r in enumerate(roles)],
               "bbox":[cuts[0],min(c["bbox"][1] for c in header),cuts[-1],max(t["bbox"][3] for t in all_bands[anchors[-1]])],
               "issues":issues,"unassigned":ambiguous,"source_kind":"pdf_words" if words is not None else "native_text",
               "review_required":bool(issues),"status":"derived_candidate"}
        tables.append(table)
        # Keep neighboring repeated reference/balance columns out of the main ledger.
        if len(others)>=2 and [r for r,_ in others[:2]]==["reference","balance"]:
            rem=others[:2]
            rcuts=column_bounds(rem,others[2:],width,y,edges)
            if rcuts and rcuts[0]>=cuts[-1]-2:
                rr=[];ru=[]
                for j in anchors:
                    vals,extra=assign(all_bands[j],["reference","balance"],rcuts)
                    rr.append(vals)
                    if extra:
                        ru.append({"row_index":len(rr)-1,"items":extra})
                if any(any(c["text"] for c in row) for row in rr):
                    tables.append({"id":ident+":remittance","page":page["page"],"kind":"reconstructed_table",
                        "role":"remittance_candidate","header":[c for _,c in rem],"rows":rr,
                        "columns":[{"role":r,"left":rcuts[k],"right":rcuts[k+1]} for k,r in enumerate(("reference","balance"))],
                        "bbox":[rcuts[0],table["bbox"][1],rcuts[-1],table["bbox"][3]],"issues":["remittance_not_ledger"]+(["ambiguous_source_items"] if ru else []),
                        "unassigned":ru,"source_kind":table["source_kind"],"review_required":True,"status":"derived_candidate"})
        occupied_until=anchors[-1]
    return tables


def needs_reinspection(page,tables):
    merged=any(isinstance(b,dict) and b.get("kind") in ("merged_table","grid_fallback") for b in page.get("blocks") or [])
    if merged:
        return True
    if tables and not any(t["review_required"] for t in tables if t["role"]=="transaction_candidate"):
        return False
    block_candidate=any(isinstance(b,dict) and b.get("kind")=="table" for b in page.get("blocks") or [])
    labels={role(raw(t)) for t in page.get("text_items") or []}
    return block_candidate or ("date" in labels and bool(labels&{"payment","invoice_amount","value","balance"}))
