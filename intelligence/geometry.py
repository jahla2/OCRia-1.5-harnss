"""Recover candidate statement rows from native cells and source text geometry.

Balance cells are row anchors. Amounts are associated only by observed x/y.
Splitting a spanning description needs explicit transaction markers and an exact
count of intersecting row anchors. No per-token boxes are fabricated.
"""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from statistics import median
import math
from .semantic import clean, MONEY_ROLES, REQUIRED, ALIASES, header_candidate, split_transactions, DATE_START, label
from .financial import money


def valid_box(b):
    return isinstance(b,(list,tuple)) and len(b)==4 and b[2]>b[0] and b[3]>b[1]


def cy(b):
    return (b[1]+b[3])/2


def source_cell(c,table_id,page):
    return {"text":clean(c.get("text")),"bbox":c.get("bbox_xyxy"),
            "source":{"page":page,"block_id":table_id,"row":c["row"],"cell":c["cell"]}}


def schema_for(table,width):
    if not width:
        return None
    row, tagged=header_candidate(table["cells"])
    if row is None or not REQUIRED.issubset({r for r,c in tagged}):
        return None
    cols=[]
    for role,c in tagged:
        b=c.get("bbox_xyxy")
        if not valid_box(b):
            return None
        # Numeric anchors use the right edge; textual columns use the left edge.
        side=2 if role in MONEY_ROLES else 0
        candidates=[v["bbox_xyxy"][side] for v in table["cells"] if v["row"]!=row
                    and valid_box(v.get("bbox_xyxy"))
                    and abs(v["bbox_xyxy"][side]-b[side])<=max(6,width*.02)
                    and (money(v["text"]) is not None if role in MONEY_ROLES else bool(clean(v["text"])))]
        pos=median(candidates) if candidates else b[side]
        cols.append({"role":role,"heading":clean(c["text"]),"alignment":"right" if side==2 else "left",
                     "anchor":pos/width,"header_box":b})
    cols.sort(key=lambda c:c["anchor"])
    return {"header_row":row,"columns":cols,"source_block":table["block_id"],"source_width":width}


def valid_schema(schema):
    if not isinstance(schema,dict) or not isinstance(schema.get("columns"),list):
        return False
    roles=[]
    for c in schema["columns"]:
        if not isinstance(c,dict) or c.get("role") not in ALIASES or c.get("alignment") not in ("left","right","center"):
            return False
        anchor=c.get("anchor")
        if not isinstance(anchor,(int,float)) or not math.isfinite(anchor) or not 0<=anchor<=1:
            return False
        roles.append(c["role"])
    return len(roles)==len(set(roles)) and REQUIRED.issubset(roles)


def alignment_diagnostics(table,tagged,width,header_row):
    """Infer left/center/right from stable same-column body geometry when available.
    These are diagnostics, not automatic table repairs."""
    result=[]
    for role,c in tagged:
        boxes=[v["bbox_xyxy"] for v in table["cells"] if v["row"]!=header_row and v["cell"]==c["cell"]
               and valid_box(v.get("bbox_xyxy")) and clean(v["text"])]
        if len(boxes)<3:
            result.append({"role":role,"alignment":"unknown","samples":len(boxes)})
            continue
        values={"left":[b[0] for b in boxes],"right":[b[2] for b in boxes],"center":[(b[0]+b[2])/2 for b in boxes]}
        medians={k:median(v) for k,v in values.items()}
        dispersion={k:median(abs(x-medians[k]) for x in v) for k,v in values.items()}
        # Use semantic preference to break equal dispersion, not an arbitrary left edge.
        pref="right" if role in MONEY_ROLES else "left"
        best=min(values,key=lambda k:(dispersion[k],k!=pref))
        result.append({"role":role,"alignment":best,"anchor_points":round(median(values[best]),3),
                       "median_deviation_points":round(dispersion[best],3),"samples":len(boxes)})
    return result


def geometry_role(item,schema,width):
    b=item["bbox"]
    if not valid_box(b):
        return None
    numeric=money(item["text"]) is not None
    choices=[]
    for c in schema["columns"]:
        role=c["role"]
        if (role in MONEY_ROLES)!=numeric:
            continue
        edge=b[2] if c["alignment"]=="right" else (b[0]+b[2])/2 if c["alignment"]=="center" else b[0]
        delta=abs(edge-c["anchor"]*width)
        if delta<=max(5,width*.018):
            choices.append((delta,role))
    choices.sort()
    if not choices or len(choices)>1 and choices[1][0]-choices[0][0]<2:
        return None
    return choices[0][1]


def item_box(obj):
    try:
        x,y,w,h=(float(obj[k]) for k in ("x","y","width","height"))
        return [x,y,x+w,y+h] if w>0 and h>0 else None
    except (KeyError,ValueError,TypeError):
        return None


def recover(table,schema,page,native_page,inherited=False):
    width=page["width"]
    items=[source_cell(c,table["block_id"],page["page"]) for c in table["cells"]
           if clean(c["text"]) and valid_box(c.get("bbox_xyxy"))
           and (inherited or c["row"]!=schema["header_row"])]
    amounts=[i for i in items if geometry_role(i,schema,width)=="balance"]
    amounts.sort(key=lambda i:cy(i["bbox"]))
    if not amounts:
        return None
    centers=[cy(i["bbox"]) for i in amounts]
    # Reject duplicate/overlapping balance anchors; do not manufacture rows.
    if any(b-a<3 for a,b in zip(centers,centers[1:])):
        return None
    heights=[i["bbox"][3]-i["bbox"][1] for i in amounts]
    tol=max(3,median(heights)*.7)
    rows=[{"id":f"{table['block_id']}:r{i}","page":page["page"],
           "fields":{"balance":item},"issues":[],"y":round(y,3)}
          for i,(item,y) in enumerate(zip(amounts,centers))]
    issues=[]
    balance_sources={tuple(i["source"].values()) for i in amounts}
    row_step=median([b-a for a,b in zip(centers,centers[1:])]) if len(centers)>1 else None
    if row_step and any(b-a>1.7*row_step for a,b in zip(centers,centers[1:])):
        issues.append("balance_row_gap_review")
    def nearest(y):
        j=bisect_left(centers,y)
        candidates=[i for i in (j-1,j) if 0<=i<len(centers)]
        return min(candidates,key=lambda i:abs(centers[i]-y)) if candidates else None
    def attach(index,role,item):
        fields=rows[index]["fields"]
        if role in fields:
            if fields[role]["text"]!=item["text"]:
                rows[index]["issues"].append("conflicting_"+role)
            return
        fields[role]=item
    def process(item,allow_split=True):
        b=item["bbox"]
        role=geometry_role(item,schema,width)
        if role is None:
            return False
        # A date and activity can be merged horizontally or vertically.
        if role=="date" and allow_split:
            parts=split_transactions(item["text"])
            if parts:
                idxs=list(range(bisect_left(centers,b[1]-tol),bisect_right(centers,b[3]+tol)))
                if len(idxs)==len(parts):
                    for k,(index,(date,activity)) in enumerate(zip(idxs,parts)):
                        for r,value in (("date",date),("activity",activity)):
                            if value:
                                attach(index,r,dict(item,text=value,derived_from_span=True,
                                                    segment_index=k))
                    if len(parts)>1:
                        issues.append("merged_transaction_span_recovered_candidate")
                    return True
                if len(parts)>1:
                    issues.append("ambiguous_merged_transaction_span")
                    return False
            if not DATE_START.fullmatch(item["text"]):
                return False
        index=nearest(cy(b))
        if index is None or abs(centers[index]-cy(b))>tol:
            return False
        if role=="date":
            m=DATE_START.fullmatch(item["text"])
            if m and m.group(2):
                return False
        attach(index,role,item)
        return True
    # Native cells first; shifted native column indices never override geometry.
    for item in items:
        if tuple(item["source"].values()) in balance_sources:
            continue
        if not process(item):
            issues.append("unassigned_native_cell")
    if any(c.get("rowspan",1)>1 for c in table["cells"] if isinstance(c.get("rowspan",1),int)):
        issues.append("native_row_span_review")
    # Recover missing non-money fields from actual text items. Group fragments
    # inside a single semantic column and balance row; never guess outside a band.
    text_roles={"date","activity","reference","due_date"}
    columns=sorted(schema["columns"],key=lambda c:c["anchor"])
    bounds=[]
    for k,c in enumerate(columns):
        if c["role"] not in text_roles:
            continue
        left=c["anchor"]*width
        # Header coordinates are on the original page; scale via the next
        # anchor if the next column is numeric, allowing room for its values.
        nxt=columns[k+1] if k+1<len(columns) else None
        right=(nxt["anchor"]*width if nxt else width)
        if nxt and nxt["role"] in MONEY_ROLES:
            header_box=nxt.get("header_box")
            source_width=schema.get("source_width",width)
            if valid_box(header_box) and source_width:
                right=min(right,header_box[0]*width/source_width)
        if right>left:
            bounds.append((c["role"],left,right))
    grouped=defaultdict(list)
    for i,obj in enumerate(native_page.get("text_items") or []):
        if not isinstance(obj,dict):
            continue
        b=item_box(obj)
        t=clean(obj.get("text"))
        if not t or not valid_box(b) or b[3]<centers[0]-tol or b[1]>centers[-1]+tol:
            continue
        if label(t):
            continue
        item={"text":t,"bbox":b,"source":{"page":page["page"],"text_item_index":i}}
        j=nearest(cy(b))
        if j is None or abs(centers[j]-cy(b))>tol:
            continue
        if geometry_role(item,schema,width)=="date" and split_transactions(t):
            # A combined source item may contain a date + activity.
            if not rows[j]["fields"].get("date") or not rows[j]["fields"].get("activity"):
                process(item)
            continue
        matches=[role for role,left,right in bounds
                 if b[0]>=left-4 and b[2]<=right+2 and b[0]<right-2]
        if len(matches)==1 and matches[0] not in rows[j]["fields"]:
            grouped[j,matches[0]].append(item)
    for (j,role),parts in grouped.items():
        if role in rows[j]["fields"]:
            continue
        parts.sort(key=lambda i:i["bbox"][0])
        # Deduplicate identical overlapping items; reject competing overlaps.
        unique=[]
        for p in parts:
            if unique and p["bbox"][0]<unique[-1]["bbox"][2]-2:
                if p["text"]==unique[-1]["text"]:
                    continue
                rows[j]["issues"].append("overlapping_source_fragments_"+role)
                unique=[]
                break
            unique.append(p)
        if not unique:
            continue
        text=" ".join(p["text"] for p in unique)
        if role in ("date","due_date"):
            m=DATE_START.fullmatch(text)
            if not m or m.group(2):
                rows[j]["issues"].append("invalid_date_fragments_"+role)
                continue
        # Require the assembled field to start close to its expected anchor.
        anchor=next(c["anchor"] for c in columns if c["role"]==role)*width
        if abs(unique[0]["bbox"][0]-anchor)>max(5,width*.018):
            rows[j]["issues"].append("fragment_anchor_mismatch_"+role)
            continue
        item={"text":text,"bbox":[min(p["bbox"][0] for p in unique),min(p["bbox"][1] for p in unique),
                                  max(p["bbox"][2] for p in unique),max(p["bbox"][3] for p in unique)],
              "source":{"page":page["page"],"text_item_indices":[p["source"]["text_item_index"] for p in unique]},
              "derived_from_fragments":True}
        attach(j,role,item)
    for row in rows:
        f=row["fields"]
        if not f.get("date") or not f.get("activity"):
            row["issues"].append("missing_transaction_identity")
        if not f.get("invoice_amount") and not f.get("payment") and "opening balance" not in f.get("activity",{}).get("text","").casefold():
            row["issues"].append("missing_transaction_amount")
        row["issues"]=sorted(set(row["issues"]))
    return {"block_id":table["block_id"],"page":page["page"],"schema":schema,
            "inherited_schema":inherited,"rows":rows,"issues":sorted(set(issues)),
            "status":"candidate"}


def continuation_matches(table,schema,width):
    if not width:
        return False
    # Must align balance plus at least one debit/payment column (one may be empty).
    if header_candidate(table["cells"])[0] is not None:
        return False
    counts=defaultdict(int)
    for c in table["cells"]:
        item={"text":clean(c["text"]),"bbox":c.get("bbox_xyxy")}
        role=geometry_role(item,schema,width)
        if role in ("balance","invoice_amount","payment"):
            counts[role]+=1
    return counts["balance"]>=2 and counts["invoice_amount"]+counts["payment"]>=1
