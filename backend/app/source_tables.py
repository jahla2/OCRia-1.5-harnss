"""Read-only table evidence; never use canonical financial calculations."""
import math
from intelligence.semantic import clean,label
from .metadata import iso

def box(obj):
    if not isinstance(obj,dict):
        return None
    b=obj.get("bbox",obj)
    try:
        if isinstance(b,(list,tuple)) and len(b)==4:
            q=list(map(float,b))
        elif all(k in b for k in ("x","y","width","height")):
            x,y,w,h=(float(b[k]) for k in ("x","y","width","height"))
            q=[x,y,x+w,y+h]
        else:
            q=[float(b[k]) for k in ("left","top","right","bottom")]
        if all(math.isfinite(v) for v in q) and q[2]>q[0] and q[3]>q[1]:
            return q
    except (TypeError,KeyError,ValueError,OverflowError):
        pass
    return None

def raw(value):
    if isinstance(value,dict):
        value=value.get("text")
    return value if isinstance(value,str) else str(value) if isinstance(value,(int,float)) else ""

def cell(value,page,block,section,row,index):
    obj=value if isinstance(value,dict) else {}
    def span(key,alias):
        v=obj.get(key,obj.get(alias,1))
        return v if type(v) is int and 1<=v<=100 else 1
    return {"text":raw(value),"bbox":box(obj),"colspan":span("colspan","col_span"),
            "rowspan":span("rowspan","row_span"),"source":{"page":page,"block_index":block,
            "section":section,"row_index":row,"cell_index":index}}

def row_values(row):
    if isinstance(row,dict):
        row=row.get("cells")
    return row if isinstance(row,list) else None

def header_roles(cells):
    roles=[label(c["text"]) for c in cells]
    return roles if len(roles)>=3 and None not in roles and len(set(roles))==len(roles) and "date" in roles and "balance" in roles else None

def native_table(page,block,i):
    n=page["page"]
    header=row_values(block.get("header")) or []
    rows=block.get("rows")
    if not isinstance(rows,list):
        return None
    output=[]
    for j,row in enumerate(rows):
        values=row_values(row)
        if values is None:
            return None
        output.append([cell(v,n,i,"rows",j,k) for k,v in enumerate(values)])
    h=[cell(v,n,i,"header",0,k) for k,v in enumerate(header)]
    if not any(c["text"].strip() for c in h+[v for row in output for v in row]):
        return None
    # Display a clearly recognized printed header from the first native row.
    if not h and output and header_roles(output[0]):
        h=output.pop(0)
    return {"id":f"p{n}:b{i}","page":n,"block_index":i,"kind":"native_table",
            "header":h,"rows":output,"bbox":box(block),"issues":[]}

def bands(page):
    items=[]
    for i,item in enumerate(page.get("text_items") or []):
        b=box(item)
        if b and raw(item).strip():
            items.append({"text":raw(item),"bbox":b,"source":{"page":page["page"],"text_item_index":i},"rowspan":1,"colspan":1})
    out=[]
    for item in sorted(items,key=lambda i:((i["bbox"][1]+i["bbox"][3])/2,i["bbox"][0])):
        b=item["bbox"]
        y=(b[1]+b[3])/2
        if not out or abs(y-out[-1][0])>max(2,min(5,(b[3]-b[1])*.55)):
            out.append((y,[item]))
        else:
            out[-1][1].append(item)
    return [sorted(group,key=lambda i:i["bbox"][0]) for _,group in out]

def geometry_tables(page):
    """Fallback for missing native transaction table: group exact text items.
    Never split merged text, normalize values, or infer missing financial cells.
    Uncertain assignments stay separately visible, not forced into columns.
    """
    all_bands=bands(page)
    results=[]
    width=page.get("width")
    if not isinstance(width,(float,int)) or width<=0:
        return results
    for i,h in enumerate(all_bands):
        if not header_roles(h):
            continue
        boundaries=[max(0,h[0]["bbox"][0]-8)]
        for a,b in zip(h,h[1:]):
            if a["bbox"][2]>=b["bbox"][0]:
                break
            # Start of the next header is the right boundary of the previous
            # column, with a small inset for text alignment variation.
            boundaries.append(b["bbox"][0]-3)
        else:
            boundaries.append(min(width,h[-1]["bbox"][2]+max(12,width*.04)))
            if any(b<=a for a,b in zip(boundaries,boundaries[1:])):
                continue
            rows=[]
            ambiguous=[]
            for group in all_bands[i+1:]:
                first=group[0]
                if abs(first["bbox"][0]-h[0]["bbox"][0])>max(8,width*.025) or not iso(clean(first["text"])):
                    break
                assigned=[[] for _ in h]
                unresolved=[]
                for c in group:
                    b=c["bbox"]
                    matches=[j for j in range(len(h)) if b[0]>=boundaries[j]-2 and b[2]<=boundaries[j+1]+2]
                    if len(matches)==1:
                        assigned[matches[0]].append(c)
                    else:
                        unresolved.append(c)
                row=[]
                for group_cells in assigned:
                    if len(group_cells)==1:
                        row.append(group_cells[0])
                    else:
                        unresolved.extend(group_cells)
                        row.append({"text":"","bbox":None,"source":None,"colspan":1,"rowspan":1})
                rows.append(row)
                if unresolved:
                    ambiguous.append({"row_index":len(rows)-1,"items":unresolved})
            if rows:
                results.append({"id":f"p{page['page']}:source:{i}","page":page["page"],
                                "kind":"source_geometry","header":h,"rows":rows,
                                "issues":["ambiguous_source_column"] if ambiguous else [],"unassigned":ambiguous})
    return results

def source_tables(native):
    tables=[]
    for page in native.get("pages",[]):
        native_tables=[]
        for i,b in enumerate(page.get("blocks") or []):
            if not isinstance(b,dict):
                continue
            if b.get("kind") in ("table","merged_table") or isinstance(b.get("rows"),list):
                t=native_table(page,b,i)
                if t:
                    native_tables.append(t)
            elif b.get("kind")=="grid_fallback":
                native_tables.append({"id":f"p{page['page']}:b{i}","page":page["page"],"kind":"unresolved_grid",
                    "header":[],"rows":[],"lines":b.get("lines") or [],"bbox":box(b),"issues":["native_grid_unresolved"]})
        tables.extend(native_tables)
        if not any(t["rows"] and header_roles(t["header"]) for t in native_tables):
            tables.extend(geometry_tables(page))
    return {"tables":tables,"row_count":sum(len(t["rows"]) for t in tables),"source":"native.json"}
