"""Automatic extraction enrichment. Original evidence and verified values are immutable."""
import copy
import re
from .metadata import CURRENCIES, iso, SUFFIX
from .agent_core import money

REQUIRED={
    "statement":("supplier","customer","currency","document_date","balance_due"),
    "invoice":("supplier","customer","currency","document_date","invoice_number","total"),
    "credit_note":("supplier","customer","currency","document_date","credit_note_number","total"),
    "purchase_order":("supplier","customer","currency","document_date","purchase_order_number","total"),
    "receipt":("supplier","currency","document_date","total"),
    "unknown":("supplier","customer","currency","document_date"),
}
LABELS={
    "balance_due":r"balance\s+due|total\s+due",
    "total":r"grand\s+total|invoice\s+total|total\s+due",
    "invoice_number":r"invoice\s*(?:number|no\.?|#)",
    "credit_note_number":r"credit\s+note\s*(?:number|no\.?|#)",
    "purchase_order_number":r"(?:purchase\s+order|PO)\s*(?:number|no\.?|#)",
}

def enrich(native,metadata):
    out=copy.deepcopy(metadata)
    fields=out.setdefault("fields",{})
    # Printed labels only; never substitute a calculated amount.
    for field,pattern in LABELS.items():
        suffix=r"(?:[A-Z]{3}\s+)?(-?[\d,]+\.\d{2})" if field in ("balance_due","total") else r"([A-Za-z0-9][A-Za-z0-9/-]{1,63})"
        rx=re.compile(r"^\s*(?:"+pattern+r")\s*:?\s*"+suffix+r"\s*$",re.I)
        for p in native.get("pages",[]):
            n=p["page"]
            items=[(x.get("text",""),{"page":n,"kind":"text_item","text_item_index":i}) for i,x in enumerate(p.get("text_items") or []) if isinstance(x,dict)]
            items.extend((line,{"page":n,"kind":"page_text","line_index":i}) for i,line in enumerate(str(p.get("text") or "").splitlines()))
            for text,src in items:
                if not isinstance(text,str):
                    continue
                m=rx.fullmatch(text)
                if not m or field in ("balance_due","total") and money(m[1]) is None:
                    continue
                candidates=fields.setdefault(field,[])
                if not any(c["value"]==m[1] for c in candidates) and len(candidates)<20:
                    candidates.append({"value":m[1],"page":n,"quote":text[:400],"source":src,"rule":"automatic_explicit_label"})
    return out

def focus_fields(overview):
    candidates=overview.get("candidates",{})
    return [f for f in REQUIRED.get(overview.get("document_type"),REQUIRED["unknown"]) if len(candidates.get(f,[]))!=1]

def relevant_evidence(index,fields):
    terms={
        "supplier":r"supplier|vendor|seller|issued by|payment advice|^to:|\bltd\b|\blimited\b|\bllc\b",
        "customer":r"customer|bill to|buyer|\bltd\b|\blimited\b|\bllc\b",
        "currency":r"\b(?:NZD|USD|AUD|EUR|GBP|PHP|CAD|JPY|SGD)\b",
        "document_date":r"as at|as of|invoice date|statement date|\b\d{1,2} [A-Za-z]{3,9} \d{4}\b",
        **LABELS,
    }
    rx=re.compile("|".join("(?:"+terms.get(f,r"$^")+")" for f in fields),re.I)
    out=[]
    seen=set()
    for item in index.items.values():
        t=item["text"]
        if item["kind"] not in ("text","line") or not t.strip() or len(t)>180 or not rx.search(t) or t in seen:
            continue
        index.expose(item["id"])
        seen.add(t)
        out.append({"id":item["id"],"text":t,"page":item["page"]})
        if len(out)>=14:
            break
    return out

def suggestions(metadata,analysis):
    out=copy.deepcopy(metadata)
    fields=out.setdefault("fields",{})
    requested=set(analysis.get("requested_fields",[]))
    added=[]
    for selected in analysis.get("selected",[]):
        field=selected["field"]
        if field not in requested:
            continue
        value=selected["source_value"].strip()
        if not value or len(value)>180:
            continue
        if field in ("supplier","customer"):
            allowed=[c["value"] for k in ("supplier","customer","unassigned_parties") for c in fields.get(k,[])]
            if value not in allowed or not SUFFIX.search(value):
                continue
            other="customer" if field=="supplier" else "supplier"
            if any(c["value"].casefold()==value.casefold() for c in fields.get(other,[])):
                continue
        elif field=="currency":
            if value not in CURRENCIES:
                continue
        elif field=="document_date":
            # A transaction date must not be promoted to a document date.
            if not re.search(r"\b(?:as at|as of|invoice date|statement date|document date|issued date|date issued)\b",selected["evidence"]["text"],re.I):
                continue
            value=iso(value)
            if value is None:
                continue
        elif field in ("balance_due","total"):
            if money(value) is None or not re.search(LABELS[field],selected["evidence"]["text"],re.I):
                continue
        elif field in LABELS:
            if not re.search(LABELS[field],selected["evidence"]["text"],re.I):
                continue
        else:
            continue
        existing=fields.setdefault(field,[])
        if any(c["value"].casefold()==value.casefold() for c in existing):
            continue
        e=selected["evidence"]
        candidate={"value":value,"page":e["page"],"quote":e["text"],"source":{"kind":"agent_evidence","id":e["id"],"page":e["page"]},"rule":"automatic_agent_suggestion","evidence":[e]}
        existing.append(candidate)
        added.append({"field":field,"candidate":candidate})
    return out,added

def table_roles(analysis):
    checks={c["table_id"]:c for c in analysis.get("financial_checks",[])}
    out=[]
    for table in analysis.get("tables",[]):
        names=[" ".join(h["text"].casefold().split()) for h in table["headings"]]
        check=checks.get(table["id"],{})
        if check.get("subtype")=="outstanding_invoice_candidate":
            role="outstanding_invoice_table"
        elif any("overdue" in n for n in names) and any("current" in n for n in names):
            role="aging_or_remittance_summary"
        elif any(n=="date" for n in names) and any("invoice" in n or "balance" in n for n in names):
            role="transaction_table_candidate"
        else:
            role="unclassified"
        out.append({"table_id":table["id"],"role":role,"status":"suggested","headings":table["headings"]})
    return out
