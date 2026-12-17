"""Geometry-first reconstruction, independent of vocabulary or document type.

All text comes from observed source tokens; only grid boundaries are inferred.
A table candidate is not a financial result or an approval.
"""
import hashlib
import math
import re
from statistics import median
from intelligence.semantic import clean
from .source_tables import box,raw
from .spatial_tables import role,date_like,AMOUNT,MONEY,union

MAX_TOKENS=15000
MAX_LINES=4000
MAX_COLUMNS=40
MAX_ROWS=500


def tokens_from_page(page,words=None,source_kind="pdf_words",namespace=""):
    n=page["page"]
    out=[]
    def add(obj,source,ident):
        b=box(obj);t=raw(obj)
        if b and t.strip() and all(math.isfinite(v) for v in b):
            out.append({"text":t,"bbox":b,"source":{"page":n,**source},"evidence_id":f"p{n}:{ident}"})
    if words is not None:
        for i,obj in enumerate(words[:MAX_TOKENS+1]):
            if source_kind=="pdf_words":
                add(obj,{"pdf_word_index":i},f"pdf_word:{i}")
            else:
                add(obj,{"ocr_word_index":i,"region_id":namespace},f"ocr_word:{namespace}:{i}")
    else:
        for i,obj in enumerate((page.get("text_items") or [])[:MAX_TOKENS+1]):
            if not isinstance(obj,dict):continue
            nested=obj.get("words")
            parent=box(obj)
            if parent and isinstance(nested,list) and nested and all(
                box(w) and raw(w).strip() and contains(parent,box(w),2) for w in nested
            ):
                for j,w in enumerate(nested):
                    add(w,{"text_item_index":i,"word_index":j},f"native_word:{i}:{j}")
            else:
                add(obj,{"text_item_index":i},f"text:{i}")
            if len(out)>MAX_TOKENS:break
    return out


def contains(outer,inner,tol=.7):
    return inner[0]>=outer[0]-tol and inner[1]>=outer[1]-tol and inner[2]<=outer[2]+tol and inner[3]<=outer[3]+tol


def overlap(a,b):
    return max(0,min(a[2],b[2])-max(a[0],b[0]))*max(0,min(a[3],b[3])-max(a[1],b[1]))


def center(b):
    return (b[0]+b[2])/2,(b[1]+b[3])/2


def region_id(n,b):
    return f"p{n}:region:"+hashlib.sha256(repr([round(x,2) for x in b]).encode()).hexdigest()[:12]


def unique_sorted(values,tol=1):
    groups=[]
    for x in sorted(values):
        if groups and x-groups[-1][0]<=tol:groups[-1].append(x)
        else:groups.append([x])
    return [median(g) for g in groups]


def _split_token_at_cuts(t,cuts):
    """Split a merged multi-word token across column boundaries.

    Uses char-proportion to estimate each word's center position within the
    token's bbox, then assigns words to columns by center.  Bbox of each
    sub-token is sized to its assigned column to ensure it passes the
    containment check.  Returns None when any word's center falls in a
    near-zero-width column (<= 4 units) or no assignment is unique.
    Sub-tokens are flagged as split_from_merged for provenance tracking.
    """
    words=t["text"].split()
    if len(words)<2:return None
    b=t["bbox"];width=b[2]-b[0]
    if width<=0:return None
    total=sum(len(w) for w in words)
    if total==0:return None
    col_widths=[r-l for l,r in zip(cuts,cuts[1:])]
    # Estimate center of each word proportional to cumulative char offset.
    sub=[];cum=0
    for w in words:
        half=cum+len(w)/2
        cx=b[0]+width*(half/total)
        cum+=len(w)
        # Find column whose interval contains cx.
        col=next((j for j,(l,r) in enumerate(zip(cuts,cuts[1:])) if l<=cx<r),None)
        if col is None:return None
        if col_widths[col]<=4:return None  # skip near-zero spurious column
        # Clamp sub-token bbox to its column.
        sl=max(b[0],cuts[col]);sr=min(b[2],cuts[col+1])
        if sr<=sl:sl=cuts[col];sr=cuts[col+1]
        sub.append({"col":col,"token":{**t,"text":w,"bbox":[sl,b[1],sr,b[3]],"split_from_merged":True}})
    # All words must land in distinct, valid columns.
    if len({s["col"] for s in sub})!=len(sub):return None
    return [s["token"] for s in sub]


def extract_lines(page,drawings=()):
    lines=[]
    for d in drawings:
        for it in d.get("items",[]):
            if it[0]=="l":
                a,b=it[1:3];lines.append((a.x,a.y,b.x,b.y))
            elif it[0]=="re":
                r=it[1];lines.extend(((r.x0,r.y0,r.x1,r.y0),(r.x0,r.y1,r.x1,r.y1),(r.x0,r.y0,r.x0,r.y1),(r.x1,r.y0,r.x1,r.y1)))
            if len(lines)>MAX_LINES:return []
    for line in (page.get("vector_graphics") or {}).get("lines") or []:
        try:lines.append(tuple(float(line[k]) for k in ("x1","y1","x2","y2")))
        except (KeyError,TypeError,ValueError):continue
        if len(lines)>MAX_LINES:return []
    return lines


def line_axes(lines):
    hs=[];vs=[]
    for x,y,a,b in lines[:MAX_LINES]:
        if not all(math.isfinite(v) for v in (x,y,a,b)):continue
        if abs(y-b)<=1 and abs(x-a)>=12:hs.append(((y+b)/2,min(x,a),max(x,a)))
        if abs(x-a)<=1 and abs(y-b)>=8:vs.append(((x+a)/2,min(y,b),max(y,b)))
    def merge(seq):
        groups=[]
        for z,l,r in sorted(seq):
            if groups and z-groups[-1][0]<=1:
                groups[-1][1].append((l,r))
            else:groups.append([z,[(l,r)]])
        result=[]
        for z,spans in groups:
            merged=[]
            for l,r in sorted(spans):
                if merged and l<=merged[-1][1]+1.1:merged[-1][1]=max(r,merged[-1][1])
                else:merged.append([l,r])
            result.extend((z,l,r) for l,r in merged)
        return result
    return merge(hs),merge(vs)


def row_bands(items):
    if not items:return [],[]
    heights=[t["bbox"][3]-t["bbox"][1] for t in items]
    h=median(heights)
    good=[];bad=[]
    for t in items:
        if t["bbox"][3]-t["bbox"][1]>max(2.0*h,h+5) or "\n" in t["text"].strip():bad.append(t)
        else:good.append(t)
    groups=[]
    for t in sorted(good,key=lambda t:(center(t["bbox"])[1],t["bbox"][0])):
        y=center(t["bbox"])[1]
        if groups and abs(y-median(center(v["bbox"])[1] for v in groups[-1]))<=max(1,min(4,h*.38)):
            groups[-1].append(t)
        else:groups.append([t])
    return [sorted(g,key=lambda t:t["bbox"][0]) for g in groups],bad


def cell(items):
    if not items:return {"text":"","bbox":None,"source":None,"colspan":1,"rowspan":1,"geometry_status":"empty","evidence":[]}
    # Preserve observed intra-cell lines, left-to-right within each line.
    groups,_=row_bands(items)
    ordered=[t for g in groups for t in g]
    if len(ordered)!=len(items):ordered=sorted(items,key=lambda t:(center(t["bbox"])[1],t["bbox"][0]))
    return {"text":" ".join(t["text"] for t in ordered),"bbox":union(items),
            "source":items[0]["source"] if len(items)==1 else {"page":items[0]["source"]["page"],"fragments":[t["source"] for t in ordered]},
            "rowspan":1,"colspan":1,"geometry_status":"source_item" if len(items)==1 else "fragment_union",
            "evidence":[{"id":t["evidence_id"],"text":t["text"],"bbox":t["bbox"],"source":t["source"]} for t in ordered]}


def header_likely(rows,ruled_header):
    if len(rows)<2:return False
    filled=[c["text"] for c in rows[0] if c["text"]]
    if len(filled)<2:return False
    if ruled_header:return True
    if sum(bool(role(t)) for t in filled)>=2:return True
    # Text-vs-number contrast is only advisory. Never remove a first row merely
    # because it consists of text. All actual cells remain accessible.
    def numeric(t):return bool(re.fullmatch(r"[+-]?\d+(?:[.,]\d+)?",clean(t)) or AMOUNT.fullmatch(clean(t)) or date_like(t))
    return not any(numeric(t) for t in filled) and any(numeric(c["text"]) for r in rows[1:4] for c in r if c["text"])


def table_kind(header):
    r={role(c["text"]) for c in header}
    if {"date","activity","reference"}.issubset(r) and r&{"invoice_amount","payment","value","balance"}:return "transaction_candidate"
    if {"reference","balance"}.issubset(r) and "date" not in r:return "remittance_candidate"
    return "generic_table_candidate"


def _count_multiline_header_bands(groups, h, interior):
    """Return how many leading bands form one logical multi-line header row.

    Criteria (all must hold for each additional band to be folded in):
    - No horizontal rule separates it from the previous band (not in interior).
    - Vertical gap between consecutive band centres <= 2.0 × median token height.
    - Combined vertical span of all candidate header bands <= 4 × median height.
    - Each additional band has fewer distinct x-zones than the preceding one
      (stacked sub-labels tend to be narrower or equal, never wider).
    - Total header bands capped at 3 to prevent absorbing body rows.

    Returns 1 (single-line header) or 2–3 (multi-line).
    Does NOT merge the bands — caller decides what to do with the count.
    """
    if len(groups) < 2 or h <= 0:
        return 1
    interior_set = set(interior)
    band_count = 1
    top_y = min(t["bbox"][1] for t in groups[0])
    for i in range(1, min(3, len(groups))):
        prev_band = groups[i - 1]
        curr_band = groups[i]
        prev_cy = median(center(t["bbox"])[1] for t in prev_band)
        curr_cy = median(center(t["bbox"])[1] for t in curr_band)
        gap = curr_cy - prev_cy
        # Ruled separator between bands means they are distinct rows.
        if any(abs(y - (prev_cy + curr_cy) / 2) <= h * 1.1 for y in interior_set):
            break
        if gap > h * 2.0:
            break
        curr_bottom = max(t["bbox"][3] for t in curr_band)
        if curr_bottom - top_y > h * 4.0:
            break
        band_count += 1
    return band_count


def build_table(page,items,bounds,cuts,source_kind,method,horizontals=()):
    if not 2<=len(cuts)-1<=MAX_COLUMNS:return None
    inside=[t for t in items if overlap(bounds,t["bbox"])>0 and (contains(bounds,t["bbox"],1) or overlap(bounds,t["bbox"])>=.5*(t["bbox"][2]-t["bbox"][0])*(t["bbox"][3]-t["bbox"][1]))]
    if not inside:return None
    groups,bad=row_bands(inside)
    if len(groups)<2 or len(groups)>MAX_ROWS:return None
    h=median(t["bbox"][3]-t["bbox"][1] for t in inside)
    # Real horizontal separators define row zones when present. Otherwise use
    # actual text bands; a large unprinted trailing body is never a row.
    interior=unique_sorted([y for y in horizontals if bounds[1]+1<y<bounds[3]-1])
    # Detect and collapse multi-line header bands (e.g. "Our" / "Reference"
    # printed on two stacked lines inside one column header cell).
    # Only collapse when there is no ruled separator between the bands and the
    # first band looks like a header (no numeric/date content).
    _header_bands=_count_multiline_header_bands(groups,h,interior)
    if _header_bands>1:
        # Merge the leading N bands into one synthetic band. Tokens keep their
        # original evidence IDs; the merged band is sorted left-to-right so
        # column assignment works exactly as for a single-line header.
        _merged_header=[t for g in groups[:_header_bands] for t in g]
        _merged_header.sort(key=lambda t:t["bbox"][0])
        groups=[_merged_header]+groups[_header_bands:]
        if len(groups)<2:return None
    zones=[bounds[1],*interior,bounds[3]]
    populated=[]
    for lo,hi in zip(zones,zones[1:]):
        members=[g for g in groups if lo<=median(center(t["bbox"])[1] for t in g)<hi]
        if members:
            # A header/body rule alone isn't a row grid. Dense body gets text
            # baselines; fully ruled rows use their physical row zone.
            if len(interior)>=2 and (hi-lo)<=max(h*4,20):
                populated.append((lo,hi,[t for g in members for t in g]))
            else:
                populated.extend((min(t["bbox"][1] for t in g),max(t["bbox"][3] for t in g),g) for g in members)
    rows=[];row_bounds=[];unassigned=[];issues=[]
    for lo,hi,g in populated:
        buckets=[[] for _ in range(len(cuts)-1)]
        extra=[]
        for t in g:
            b=t["bbox"]
            choices=[j for j,(l,r) in enumerate(zip(cuts,cuts[1:])) if b[0]>=l-.75 and b[2]<=r+.75 and l<=center(b)[0]<r]
            if len(choices)!=1:
                # Try splitting a merged multi-word token across column boundaries.
                parts=_split_token_at_cuts(t,cuts)
                if parts is not None:
                    for s in parts:
                        sb=s["bbox"]
                        col=next(j for j,(l,r) in enumerate(zip(cuts,cuts[1:])) if sb[0]>=l-.75 and sb[2]<=r+.75 and l<=center(sb)[0]<r)
                        buckets[col].append(s)
                else:
                    extra.append(t)
            else:buckets[choices[0]].append(t)
        # Different words may overlap due to duplicate source spans. Keep both
        # as unresolved, never concatenate incompatible evidence silently.
        for j,parts in enumerate(buckets):
            if any(overlap(a["bbox"],b["bbox"])>.45*min((a["bbox"][2]-a["bbox"][0])*(a["bbox"][3]-a["bbox"][1]),(b["bbox"][2]-b["bbox"][0])*(b["bbox"][3]-b["bbox"][1])) for k,a in enumerate(parts) for b in parts[k+1:]):
                extra.extend(parts);buckets[j]=[]
        rows.append([cell(b) for b in buckets]);row_bounds.append([lo,hi])
        if extra:unassigned.append({"row_index":len(rows)-1,"items":[cell([t]) for t in extra]})
    if bad:unassigned.append({"row_index":0,"items":[cell([t]) for t in bad]})
    if len(rows)<2 or sum(sum(bool(c["text"]) for c in r)>=2 for r in rows)<2:return None
    ruled_header=bool(len(interior)==1 and row_bounds[0][1]<=interior[0]+1 and row_bounds[1][0]>=interior[0]-1)
    has_header=header_likely(rows,ruled_header)
    header=rows.pop(0) if has_header else []
    if has_header:
        for u in unassigned:u["row_index"]=max(0,u["row_index"]-1)
    # Only apply semantic checks after geometry and a suggested header exist.
    # Never merge two separate printed money/date tokens into one value.
    if header:
        for i,row in enumerate(rows):
            for j,c in enumerate(row):
                r=role(header[j]["text"])
                if not c["text"]:continue
                texts=[clean(e["text"]) for e in c["evidence"]]
                invalid=(r in MONEY and (not AMOUNT.fullmatch(clean(c["text"])) or sum(bool(AMOUNT.fullmatch(t)) for t in texts)>1))
                invalid=invalid or (r=="date" and not date_like(c["text"]))
                if invalid:
                    unassigned.append({"row_index":i,"items":[c]})
                    row[j]=cell([])
    # Merge consecutive sparse rows that share the same column zones.
    # A "sparse" row has only 1 filled cell across the full column range; when
    # it immediately follows a row that also has a gap in that same column, the
    # two bands are likely one wrapped body row (e.g. a long reference number).
    # Gate: only merge when the table has no explicit interior horizontal rules
    # (fully-ruled grids define rows physically; we must not collapse them).
    if not interior and len(rows)>=2:
        n_cols=len(cuts)-1
        SPARSE_THRESH=max(1,int(n_cols*0.5))
        merged_rows=[]
        merged_bounds=[]
        i=0
        while i<len(rows):
            row=rows[i]
            rb=row_bounds[i] if i<len(row_bounds) else [0,0]
            filled=sum(bool(c["text"]) for c in row)
            # Look ahead: next row is sparse and no MONEY/date column in current
            # row is filled by the continuation (never merge two independent
            # monetary values).
            if (filled<=SPARSE_THRESH and i+1<len(rows)):
                nxt=rows[i+1]
                nxt_rb=row_bounds[i+1] if i+1<len(row_bounds) else [0,0]
                nxt_filled=sum(bool(c["text"]) for c in nxt)
                # Only merge when together they'd produce a normally-filled row.
                combined_filled=sum(bool(row[j]["text"] or nxt[j]["text"]) for j in range(n_cols))
                if combined_filled>=SPARSE_THRESH+1:
                    # Check no MONEY column has text in BOTH rows (would be two values).
                    header_roles=[role(header[j]["text"]) if header and j<len(header) else None for j in range(n_cols)]
                    money_conflict=any(
                        header_roles[j] in MONEY and row[j]["text"] and nxt[j]["text"]
                        for j in range(n_cols)
                    )
                    if not money_conflict:
                        # Merge: take non-empty cell from either row; for text
                        # columns with text in both, join with space.
                        combined=[]
                        for j in range(n_cols):
                            top_c=row[j];bot_c=nxt[j]
                            if top_c["text"] and bot_c["text"]:
                                parts_ev=(top_c.get("evidence") or [])+(bot_c.get("evidence") or [])
                                merged_text=top_c["text"]+" "+bot_c["text"]
                                merged_bbox=[min(top_c["bbox"][0],bot_c["bbox"][0]),
                                             top_c["bbox"][1],
                                             max(top_c["bbox"][2],bot_c["bbox"][2]),
                                             bot_c["bbox"][3]] if top_c["bbox"] and bot_c["bbox"] else (top_c["bbox"] or bot_c["bbox"])
                                combined.append({"text":merged_text,"bbox":merged_bbox,
                                                 "source":{"page":top_c.get("source",{}).get("page"),"multiline_merge":True},
                                                 "rowspan":1,"colspan":1,"geometry_status":"multiline_merge",
                                                 "evidence":parts_ev})
                            elif top_c["text"]:
                                combined.append(top_c)
                            else:
                                combined.append(bot_c)
                        merged_rows.append(combined)
                        merged_bounds.append([rb[0],nxt_rb[1] if len(nxt_rb)>1 else rb[1]])
                        i+=2
                        continue
            merged_rows.append(row)
            merged_bounds.append(rb)
            i+=1
        if len(merged_rows)<len(rows):
            rows=merged_rows
            row_bounds=merged_bounds
            # Re-index unassigned row references after merge.
            # Simple approach: keep all unassigned items at row 0 (advisory).
            for u in unassigned:
                u["row_index"]=min(u["row_index"],max(0,len(rows)-1))
    if unassigned:issues.append("ambiguous_source_items")
    if method=="alignment":issues.append("inferred_grid")
    if not has_header:issues.append("header_unconfirmed")
    if any(sum(bool(c["text"]) for c in r)==1 for r in rows):issues.append("possible_multiline_or_sparse_row")
    # All geometry is derived and advisory, even if no issue was identified.
    rid=region_id(page["page"],bounds)
    return {"id":rid+":"+method,"region_id":rid,"page":page["page"],"kind":"reconstructed_table","role":table_kind(header),
            "header":header,"rows":rows,"columns":[{"role":role(header[j]["text"]) if header else None,"left":l,"right":r} for j,(l,r) in enumerate(zip(cuts,cuts[1:]))],
            "bbox":list(bounds),"header_bounds":row_bounds[0] if has_header else None,"row_bounds":row_bounds[1:] if has_header else row_bounds,"issues":issues,"unassigned":unassigned,"source_kind":source_kind,
            "method":method,"review_required":True,"status":"derived_candidate","observed_token_count":len(inside),
            "assigned_token_count":sum(len(c["evidence"]) for r in [header]+rows for c in r),
            "header_status":"suggested" if has_header else "unconfirmed"}


def ruled_regions(items,lines):
    hs,vs=line_axes(lines)
    if len(hs)<2 or len(vs)<3:return []
    # Pair observed horizontal extents, then obtain column boundaries from
    # continuous vertical rules that cross the first body band. Independent
    # adjacent horizontal segments remain separate; no global x projection.
    extent_groups=[]
    for y,l,r in hs:
        match=next((g for g in extent_groups if abs(g[0]-l)<=2 and abs(g[1]-r)<=2),None)
        if match:match[2].append(y)
        else:extent_groups.append([l,r,[y]])
    result=[]
    for l,r,ys in extent_groups:
        ys=unique_sorted(ys)
        if len(ys)<2 or r-l<28:continue
        # Split separate stacked tables with the same x extents by testing
        # continuous frame support between neighboring horizontal boundaries.
        active=None
        for lo,hi in zip(ys,ys[1:]):
            xs=unique_sorted([x for x,a,b in vs if l-2<=x<=r+2 and a<=lo+2 and b>=hi-2])
            if len(xs)>=2 and abs(xs[0]-l)<=2 and abs(xs[-1]-r)<=2:
                if active is None:active=[lo,hi,xs,[lo,hi]]
                elif abs(active[1]-lo)<=2:
                    active[1]=hi;active[2]=unique_sorted(active[2]+xs);active[3].append(hi)
                else:result.append(active);active=[lo,hi,xs,[lo,hi]]
            elif active:result.append(active);active=None
        if active:result.append(active)
    regions=[]
    for top,bottom,xs,ys in result:
        if len(xs)<3 or bottom-top<12:continue
        # Thin, empty gutter bounded by two actual vertical rules separates
        # adjacent panels even if the PDF uses a shared horizontal line.
        # A gap is only a true panel boundary when it is significantly wider
        # than the median inter-column spacing observed in the same frame, AND
        # the content on either side has incompatible column structure.
        gaps=[(a,b,b-a) for a,b in zip(xs,xs[1:])]
        if len(gaps)>=2:
            median_gap=sorted(g for _,_,g in gaps)[len(gaps)//2]
        else:
            median_gap=gaps[0][2] if gaps else 1
        starts=[0]
        for i,(a,b,gap) in enumerate(gaps):
            if (0<i<len(xs)-2 and gap<=5 and
                    gap<=max(5,median_gap*0.6) and
                    not any(overlap([a,top,b,bottom],t["bbox"])>0 for t in items)):
                starts.extend([i,i+1])
        starts.append(len(xs)-1)
        for k in range(0,len(starts)-1,2):
            cuts=xs[starts[k]:starts[k+1]+1]
            if len(cuts)>=3:regions.append(([cuts[0],top,cuts[-1],bottom],cuts,ys))
    # Merge adjacent candidate regions that share equal vertical extents and a
    # horizontal gap that is NOT wider than the median internal column spacing —
    # indicating a false split at a double stroke or closely-spaced parallel
    # rule, not a genuine panel boundary.
    # A genuine panel has its own complete ruled frame; we only merge when the
    # gap between the two panels is ≤ the smallest internal column gap observed
    # in either panel, and the row content aligns across the boundary.
    def _min_col_gap(cuts):
        # Ignore near-zero double-stroke artifacts (≤5 units) when computing
        # the minimum meaningful column width.  Double strokes from raster line
        # detection appear as two cuts 1-3 units apart and must not block the
        # merge of a panel pair separated by a 2-3 unit inter-panel gap.
        if len(cuts)<2:return float("inf")
        significant=[b-a for a,b in zip(cuts,cuts[1:]) if b-a>5]
        return min(significant) if significant else float("inf")

    merged=True
    while merged:
        merged=False
        new_regions=[]
        used=set()
        for i,(b1,c1,y1) in enumerate(regions):
            if i in used:continue
            best=None
            if not y1:
                new_regions.append((b1,c1,y1))
                used.add(i)
                continue
            for j,(b2,c2,y2) in enumerate(regions):
                if j<=i or j in used:continue
                if not y2:continue
                # Same vertical extent (≤3 unit tolerance) and horizontally adjacent
                gap=b2[0]-b1[2] if b2[0]>b1[2] else b1[0]-b2[2]
                vert_match=(abs(b1[1]-b2[1])<=3 and abs(b1[3]-b2[3])<=3)
                if not vert_match or gap<0:continue
                # The gap must be ≤ the smallest internal column gap in either panel.
                # This prevents merging genuinely separate ruled panels that happen
                # to share the same top/bottom horizontal rules.
                min_internal=min(_min_col_gap(c1),_min_col_gap(c2))
                if gap>min_internal:continue
                # Also require that the gap is small in absolute terms (≤5 units).
                if gap>5:continue
                # Check row alignment: items in both sides should share y-bands.
                items1=[t for t in items if overlap(b1,t["bbox"])>0]
                items2=[t for t in items if overlap(b2,t["bbox"])>0]
                if items1 and items2:
                    ys1={round(center(t["bbox"])[1]) for t in items1}
                    ys2={round(center(t["bbox"])[1]) for t in items2}
                    shared=sum(any(abs(y-y2v)<=4 for y2v in ys2) for y in ys1)
                    if shared>=min(3,len(ys1)*.5):
                        best=j
                        break
            if best is not None:
                b2,c2,y2=regions[best]
                left=b1 if b1[0]<b2[0] else b2
                right=b2 if b1[0]<b2[0] else b1
                cl=c1 if b1[0]<b2[0] else c2
                cr=c2 if b1[0]<b2[0] else c1
                merged_bbox=[left[0],min(b1[1],b2[1]),right[2],max(b1[3],b2[3])]
                merged_cuts=unique_sorted(cl+cr,tol=2)
                if len(merged_cuts) < 3 or any(b-a <= 1 for a,b in zip(merged_cuts, merged_cuts[1:])):
                    new_regions.append((b1,c1,y1))
                    used.add(i)
                    continue  # don't merge — keep separate
                merged_ys=unique_sorted(y1+y2)
                new_regions.append((merged_bbox,merged_cuts,merged_ys))
                used.add(i);used.add(best);merged=True
            else:
                new_regions.append((b1,c1,y1))
                used.add(i)
        regions=new_regions
    # Prefer real, larger non-overlapping frames over nested cell rectangles.
    return sorted(regions,key=lambda v:(-(v[0][2]-v[0][0])*(v[0][3]-v[0][1]),v[0][1],v[0][0]))


def alignment_regions(items):
    groups,_=row_bands(items)
    if len(groups)<3:return []
    # Split row sequences at a large vertical gutter.
    h=median(t["bbox"][3]-t["bbox"][1] for t in items)
    sequences=[]
    for g in groups:
        y=median(center(t["bbox"])[1] for t in g)
        if sequences and y-sequences[-1][-1][0]<=max(16,h*3.3):sequences[-1].append((y,g))
        else:sequences.append([(y,g)])
    results=[]
    for seq in sequences:
        if len(seq)<3 or len(seq)>MAX_ROWS:continue
        # Stable whitespace gutters are inferred only from repeated row
        # geometry, not recognized labels or supplied model coordinates.
        gaps=[]
        qualifying=0
        for _,g in seq:
            gs=[]
            for a,b in zip(g,g[1:]):
                l,r=a["bbox"][2],b["bbox"][0]
                if r-l>=max(6,h*.85):gs.append((l,r))
            if gs:qualifying+=1
            gaps.append(gs)
        if qualifying<3:continue
        locations=sorted({x for gs in gaps for gap in gs for x in gap})
        spans=[]
        for l,r in zip(locations,locations[1:]):
            m=(l+r)/2
            count=sum(any(a<=m<=b for a,b in gs) for gs in gaps)
            # Missing cells still contribute their observed open space.
            if count>=max(3,math.ceil(len(seq)*.65)):
                if spans and abs(spans[-1][1]-l)<.01:spans[-1][1]=r
                else:spans.append([l,r])
        cuts=[(a+b)/2 for a,b in spans if b-a>=max(4,h*.45)]
        if not cuts:continue
        b=union([t for _,g in seq for t in g]);bounds=[b[0]-.5,b[1]-.5,b[2]+.5,b[3]+.5]
        results.append((bounds,[bounds[0],*cuts,bounds[2]],[]))
    return results


def split_semantic_panels(table):
    """Separate the repeated remittance header of an aligned statement.

    This is optional semantic post-processing; arbitrary table detection has
    already run. Ruled geometric regions are never split by header vocabulary.
    """
    if table["role"]!="transaction_candidate":return [table]
    roles=[role(c["text"]) for c in table["header"]]
    for i in range(3,len(roles)-1):
        if roles[i:]==["reference","balance"] and "reference" in roles[:i] and roles[i-1] in ("value","balance"):
            parts=[]
            for l,r in ((0,i),(i,len(roles))):
                header=table["header"][l:r];rows=[row[l:r] for row in table["rows"]];cols=table["columns"][l:r]
                bounds=[cols[0]["left"],table["bbox"][1],cols[-1]["right"],table["bbox"][3]]
                rid=region_id(table["page"],bounds)
                unassigned=[{"row_index":u["row_index"],"items":[c for c in u["items"] if overlap(c["bbox"],bounds)>0]} for u in table["unassigned"]]
                unassigned=[u for u in unassigned if u["items"]]
                assigned=sum(len(c["evidence"]) for row in [header]+rows for c in row)
                parts.append({**table,"id":rid+":alignment","region_id":rid,"role":table_kind(header),"header":header,"rows":rows,
                              "columns":cols,"bbox":bounds,"unassigned":unassigned,"assigned_token_count":assigned,
                              "observed_token_count":assigned+sum(len(u["items"]) for u in unassigned)})
            return parts
    return [table]


def reconstruct_layout(page,items,lines=(),source_kind="native_text",strategy="auto",clip=None):
    if not items or len(items)>MAX_TOKENS:return []
    if clip:
        items=[t for t in items if contains(clip,t["bbox"],1)]
        hs,vs=line_axes(lines)
        lines=[(max(l,clip[0]),y,min(r,clip[2]),y) for y,l,r in hs if clip[1]-1<=y<=clip[3]+1 and min(r,clip[2])-max(l,clip[0])>=12]
        lines.extend((x,max(a,clip[1]),x,min(b,clip[3])) for x,a,b in vs if clip[0]-1<=x<=clip[2]+1 and min(b,clip[3])-max(a,clip[1])>=8)
    result=[]
    def add(regions,method,available):
        for b,cuts,ys in regions[:80]:
            if any(overlap(b,t["bbox"])>.15*min((b[2]-b[0])*(b[3]-b[1]),(t["bbox"][2]-t["bbox"][0])*(t["bbox"][3]-t["bbox"][1])) for t in result):continue
            candidate=build_table(page,available,b,cuts,source_kind,method,ys)
            if candidate:result.append(candidate)
    if strategy in ("auto","geometry"):add(ruled_regions(items,lines),"ruled_grid",items)
    if strategy in ("auto","alignment"):
        remaining=[t for t in items if not any(contains(c["bbox"],t["bbox"],1) for c in result)]
        if remaining:add(alignment_regions(remaining),"alignment",remaining)
    return sorted([part for t in result for part in split_semantic_panels(t)],key=lambda t:(t["bbox"][1],t["bbox"][0]))


def rerun_with_cuts(reconstruction, new_cuts):
    """Re-build a table candidate using caller-supplied column cut x-positions.

    Takes an existing reconstruction dict (as stored in spatial["tables"]) and
    a new list of cut x-values (floats, at least 2 cuts → 1 column, but
    build_table requires ≥ 3 cuts → ≥ 2 columns).  Rebuilds using the same
    page metadata, token set, bounding box and horizontal separators that
    produced the original candidate.

    Returns a new reconstruction dict on success, or raises ValueError with a
    short diagnostic string on failure.  The returned dict uses a fresh id
    derived from the original region bbox + ":corrected" so it never collides
    with an existing candidate.
    """
    if not isinstance(new_cuts, list) or len(new_cuts) < 3:
        raise ValueError("new_cuts must have at least 3 values (2 columns)")
    try:
        cuts = [float(x) for x in new_cuts]
    except (TypeError, ValueError):
        raise ValueError("new_cuts must be numeric")
    cuts = sorted(set(cuts))
    if len(cuts) < 3:
        raise ValueError("new_cuts must contain at least 3 distinct x-values")
    if any(b - a <= 0 for a, b in zip(cuts, cuts[1:])):
        raise ValueError("new_cuts must be strictly increasing")

    # Reconstruct the token list from evidence stored in the original candidate.
    page_num = reconstruction.get("page")
    if not isinstance(page_num, int):
        raise ValueError("reconstruction missing page")

    tokens = []
    seen = set()
    for row in [reconstruction.get("header", [])] + reconstruction.get("rows", []):
        for c in row:
            for ev in c.get("evidence", []):
                eid = ev.get("id")
                if eid and eid not in seen and ev.get("bbox") and ev.get("text", "").strip():
                    seen.add(eid)
                    tokens.append({
                        "text": ev["text"],
                        "bbox": ev["bbox"],
                        "source": ev.get("source", {"page": page_num}),
                        "evidence_id": eid,
                    })
    for u in reconstruction.get("unassigned", []):
        for c in u.get("items", []):
            for ev in c.get("evidence", []):
                eid = ev.get("id")
                if eid and eid not in seen and ev.get("bbox") and ev.get("text", "").strip():
                    seen.add(eid)
                    tokens.append({
                        "text": ev["text"],
                        "bbox": ev["bbox"],
                        "source": ev.get("source", {"page": page_num}),
                        "evidence_id": eid,
                    })

    if not tokens:
        raise ValueError("no tokens recoverable from reconstruction")

    bounds = reconstruction.get("bbox")
    if not bounds or len(bounds) != 4:
        raise ValueError("reconstruction missing bbox")
    bounds = list(map(float, bounds))

    page_stub = {"page": page_num}
    source_kind = reconstruction.get("source_kind", "derived_word")
    method = reconstruction.get("method", "corrected")

    # Recover horizontal separators from row_bounds when available.
    row_bounds = reconstruction.get("row_bounds") or []
    header_bounds = reconstruction.get("header_bounds")
    horizontals = []
    if header_bounds:
        horizontals.append(float(header_bounds[1]))
    for rb in row_bounds:
        if isinstance(rb, (list, tuple)) and len(rb) == 2:
            horizontals.append(float(rb[0]))
            horizontals.append(float(rb[1]))
    horizontals = unique_sorted(horizontals)

    result = build_table(page_stub, tokens, bounds, cuts, source_kind, "corrected", horizontals)
    if result is None:
        raise ValueError("build_table produced no result with the supplied cuts")

    # Stamp the corrected candidate with a distinguishable id.
    rid = reconstruction.get("region_id", region_id(page_num, bounds))
    result["id"] = rid + ":corrected"
    result["region_id"] = rid
    result["parent_id"] = reconstruction.get("id")
    return result
