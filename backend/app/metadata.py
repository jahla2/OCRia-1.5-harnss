"""Conservative, source-backed document metadata candidates, not verified identities."""
import re
from collections import defaultdict
from datetime import date, datetime
from intelligence.semantic import clean

FIELDS=("supplier","customer","currency","document_date","period_start","period_end")
CURRENCIES="NZD USD AUD CAD GBP EUR PHP JPY SGD HKD CNY INR CHF SEK NOK DKK AED SAR ZAR MYR THB IDR KRW TWD MXN BRL PLN CZK".split()
CODES="|".join(CURRENCIES)
DATE=r"(?:\d{4}-\d{2}-\d{2}|\d{1,2}[ /.-][A-Za-z]{3,9}[ /.-]\d{4}|\d{1,2}[/.-]\d{1,2}[/.-]\d{4})"
PARTY=re.compile(r"^(supplier|vendor|seller|issued by|from|customer|bill to|billed to|sold to|buyer|account holder)\s*:\s*(.{2,180})$",re.I)
PERIOD=re.compile(r"^(?:statement period|billing period|period|date range)\s*:?\s*("+DATE+r")\s*(?:to|through|–|—|\s-\s)\s*("+DATE+r")$",re.I)
DOC_DATE=re.compile(r"^(?:statement date|invoice date|document date|issued date|as at|as of|date issued)\s*:?\s*("+DATE+r")$",re.I)
SUFFIX=re.compile(r"\b(?:Ltd\.?|Limited|LLC|Inc\.?|Corporation|Corp\.?|Pty\.?|LLP|GmbH|PLC)(?:\s*\([A-Za-z0-9 ]{1,8}\))?\s*$",re.I)

def iso(value):
    value=clean(value)
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        pass
    for fmt in ("%d %b %Y","%d %B %Y"):
        try:
            return datetime.strptime(re.sub(r"[/.-]"," ",value),fmt).date().isoformat()
        except ValueError:
            pass
    m=re.fullmatch(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})",value)
    if m:
        a,b,y=map(int,m.groups())
        # Do not infer locale for ambiguous day/month numbers.
        if a<=12 and b<=12 and a!=b:
            return None
        try:
            return date(y,b,a).isoformat() if a>12 or a==b else date(y,a,b).isoformat()
        except ValueError:
            return None
    return None

def extract(native,canonical):
    result={k:[] for k in FIELDS}
    result["unassigned_parties"]=[]
    header_parties=[]
    remittance_parties=[]
    seen=defaultdict(set)
    def add(field,value,page,quote,source,rule):
        if not value or len(value)>180:
            return
        key=value.casefold()
        if key in seen[field] or len(result[field])>=20:
            return
        seen[field].add(key)
        result[field].append({"value":value,"page":page,"quote":quote[:400],"source":source,"rule":rule})
    for page in native.get("pages",[]):
        n=page.get("page")
        # Page lines plus individual items cover labels even when layout blocks omit them.
        lines=str(page.get("text") or "").splitlines()
        sources=[(line,{"page":n,"line_index":i,"kind":"page_text"}) for i,line in enumerate(lines)]
        for i in range(len(lines)-1):
            if re.fullmatch(r"(?:as at|as of|statement date|invoice date|document date|issued date|date issued)\s*:?",clean(lines[i]),re.I) and re.fullmatch(DATE,clean(lines[i+1]),re.I):
                sources.append((clean(lines[i])+" "+clean(lines[i+1]),{"page":n,"line_indices":[i,i+1],"kind":"page_text_pair"}))
        sources.extend((item.get("text",""),{"page":n,"text_item_index":i,"kind":"text_item"}) for i,item in enumerate(page.get("text_items") or []) if isinstance(item,dict))
        # Preserve actual column gaps before normalization.
        segments=[]
        for line,src in sources:
            if not isinstance(line,str):
                continue
            for part in re.split(r"\n|\t+| {2,}",line):
                if part.strip() and part!=line:
                    segments.append((part,src))
        sources.extend(segments)
        # Match separate date-label/date items on the same horizontal anchor.
        positioned=[]
        for i,item in enumerate(page.get("text_items") or []):
            if not isinstance(item,dict):
                continue
            try:
                positioned.append((i,clean(item.get("text")),float(item["x"]),float(item["y"]),float(item["height"])))
            except (KeyError,ValueError,TypeError):
                continue
        for i,t,x,y,h in positioned:
            if not re.fullmatch(r"(?:as at|as of|statement date|invoice date|document date|issued date|date issued)\s*:?",t,re.I):
                continue
            matches=[(j,v) for j,v,x2,y2,h2 in positioned if 0<y2-y<=max(25,h*3) and abs(x2-x)<=12 and iso(v)]
            if len(matches)==1:
                j,v=matches[0]
                sources.append((t+" "+v,{"page":n,"text_item_indices":[i,j],"kind":"spatial_date_pair"}))
        for line,source in sources:
            line=clean(line)
            if not line or len(line)>400:
                continue
            m=PARTY.fullmatch(line)
            if m:
                role="supplier" if m[1].casefold() in ("supplier","vendor","seller","issued by","from") else "customer"
                add(role,m[2],n,line,source,"explicit_party_label")
            elif n==1 and len(line)<120 and SUFFIX.search(line):
                add("unassigned_parties",line,n,line,source,"company_name_without_verified_role")
                if source.get("kind")=="text_item":
                    item=page["text_items"][source["text_item_index"]]
                    y=item.get("y")
                    height=page.get("height")
                    if isinstance(y,(int,float)) and isinstance(height,(int,float)) and y<height*.4:
                        header_parties.append((line,n,source))
            if source.get("kind")=="page_text":
                j=source["line_index"]
                m_to=re.fullmatch(r"To\s*:\s*(.+)",line,re.I)
                if m_to and SUFFIX.search(m_to[1]) and any("payment advice" in clean(v).casefold() for v in lines[:j]):
                    remittance_parties.append((m_to[1],n,source))
            # Explicit currency label or financial heading; no inference from $ or country.
            if re.search(r"\b(?:currency|balance|total|amount|payment|invoice|due)\b",line,re.I):
                for code in re.findall(r"\b(?:"+CODES+r")\b",line):
                    add("currency",code,n,line,source,"explicit_currency_code")
            m=PERIOD.fullmatch(line)
            if m:
                a,b=iso(m[1]),iso(m[2])
                if a and b and a<=b:
                    add("period_start",a,n,line,source,"explicit_period")
                    add("period_end",b,n,line,source,"explicit_period")
            m=DOC_DATE.fullmatch(line)
            if m:
                add("document_date",iso(m[1]),n,line,source,"explicit_document_date")
    # Explicit remittance recipient that also appears in the header.
    # The other unique header company is only a candidate, not a verified role.
    header={v.casefold():(v,n,s) for v,n,s in header_parties}
    payees={v.casefold():(v,n,s) for v,n,s in remittance_parties if v.casefold() in header}
    if len(payees)==1:
        key,(v,n,s)=next(iter(payees.items()))
        add("supplier",v,n,"To: "+v,s,"remittance_recipient_matches_header")
        others=[x for k,x in header.items() if k!=key]
        if len(others)==1 and not result["customer"]:
            v,n,s=others[0]
            add("customer",v,n,v,s,"other_header_company_candidate")
    dates=[]
    for statement in canonical.get("statements",[]):
        for row in statement.get("rows",[]):
            value=iso(row.get("fields",{}).get("date",{}).get("text"))
            if value:
                dates.append(value)
    return {"fields":result,"document_type":canonical.get("classification",{}).get("type","unknown"),
            "observed_transaction_dates":{"earliest":min(dates),"latest":max(dates),"parseable_count":len(dates)} if dates else None,
            "status":"unverified","version":2}
