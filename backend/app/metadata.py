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
SUFFIX=re.compile(r"\b(?:Ltd\.?|Limited|LLC|Inc\.?|Corporation|Corp\.?|Pty\.?|LLP|GmbH|PLC)\s*$",re.I)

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
        for line,source in sources:
            line=clean(line)
            if not line or len(line)>400:
                continue
            m=PARTY.fullmatch(line)
            if m:
                role="supplier" if m[1].casefold() in ("supplier","vendor","seller","issued by","from") else "customer"
                add(role,m[2],n,line,source,"explicit_party_label")
            elif n==1 and source.get("kind")=="page_text" and source["line_index"]<45 and len(line)<120 and SUFFIX.search(line):
                add("unassigned_parties",line,n,line,source,"company_name_without_verified_role")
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
    dates=[]
    for statement in canonical.get("statements",[]):
        for row in statement.get("rows",[]):
            value=iso(row.get("fields",{}).get("date",{}).get("text"))
            if value:
                dates.append(value)
    return {"fields":result,"document_type":canonical.get("classification",{}).get("type","unknown"),
            "observed_transaction_dates":{"earliest":min(dates),"latest":max(dates),"parseable_count":len(dates)} if dates else None,
            "status":"unverified","version":1}
