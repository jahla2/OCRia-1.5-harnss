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
            if len(choices)!=1:extra.append(t)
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
        starts=[0]
        for i,(a,b) in enumerate(zip(xs,xs[1:])):
            if 0<i<len(xs)-2 and b-a<=5 and not any(overlap([a,top,b,bottom],t["bbox"])>0 for t in items):
                starts.extend([i,i+1])
        starts.append(len(xs)-1)
        for k in range(0,len(starts)-1,2):
            cuts=xs[starts[k]:starts[k+1]+1]
            if len(cuts)>=3:regions.append(([cuts[0],top,cuts[-1],bottom],cuts,ys))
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
    if table["method"]!="alignment" or table["role"]!="transaction_candidate":return [table]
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
