"""Automatic extraction enrichment. Original evidence and verified values are immutable."""
import copy
import re
from .metadata import CURRENCIES, iso, SUFFIX
from .agent_core import money

REQUIRED={
    "statement":("supplier","customer","currency","document_date","balance_due"),
    "invoice":("supplier","customer","currency","document_date","invoice_number","tax","total"),
    "credit_note":("supplier","customer","currency","document_date","credit_note_number","subtotal","tax","total"),
    "purchase_order":("supplier","customer","currency","document_date","purchase_order_number","total"),
    "receipt":("supplier","currency","document_date","total"),
    "unknown":("supplier","customer","currency","document_date"),
}
LABELS={
    "balance_due":r"balance\s+due|total\s+due",
    "total":r"grand\s+total|invoice\s+total|total\s+due(?:\s*\([A-Z]{3}\))?|amount\s+due",
    "invoice_number":r"invoice\s*(?:number|no\.?|#)",
    "credit_note_number":r"credit\s+note\s*(?:number|no\.?|#)",
    "purchase_order_number":r"(?:purchase\s+order|PO)\s*(?:number|no\.?|#)",
    "tax":r"(?:gst|vat|tax\s+amount|tax)\b(?!\s+rate)",
    "subtotal":r"sub\s*total|net\s+amount",
    "payment_terms":r"payment\s+terms?",
    "opening_balance":r"opening\s+balance|brought\s+forward",
    "total_invoiced":r"total\s+invoiced|total\s+charges?",
    "total_paid":r"total\s+paid|total\s+payments?",
    "tax_rate":r"(?:gst|vat|tax)\s+rate",
    "receipt_number":r"receipt\s*(?:number|no\.?|#)",
    "delivery_date":r"delivery\s+date|required\s+date|ship\s+date",
    "reason":r"reason|note",
}

def enrich(native,metadata):
    out=copy.deepcopy(metadata)
    fields=out.setdefault("fields",{})
    _amount_fields={"balance_due","total","subtotal","tax","opening_balance","total_invoiced","total_paid"}
    _text_fields={"payment_terms","reason","receipt_number","delivery_date","tax_rate"}
    # Printed labels only; never substitute a calculated amount.
    for field,pattern in LABELS.items():
        if field in _amount_fields:
            suffix=r"(?:[A-Z]{3}\s+)?(-?[\d,]+\.\d{2})"
        elif field in _text_fields:
            suffix=r"([A-Za-z0-9][^\n]{1,80})"
        else:
            suffix=r"([A-Za-z0-9][A-Za-z0-9/-]{1,63})"
        _cur=r"(?:\(?[A-Z]{3}\)?\s*)?"
        label_rx=re.compile(r"^\s*(?:"+pattern+r")\s*"+_cur+r":?\s*$",re.I)
        full_rx=re.compile(r"^\s*(?:"+pattern+r")\s*"+_cur+r":?\s*"+suffix+r"\s*$",re.I)
        for p in native.get("pages",[]):
            n=p["page"]
            # Single-item match (label+value on same text item / page line)
            items=[(x.get("text",""),{"page":n,"kind":"text_item","text_item_index":i}) for i,x in enumerate(p.get("text_items") or []) if isinstance(x,dict)]
            items.extend((line,{"page":n,"kind":"page_text","line_index":i}) for i,line in enumerate(str(p.get("text") or "").splitlines()))
            for text,src in items:
                if not isinstance(text,str):
                    continue
                m=full_rx.fullmatch(text)
                if not m or field in _amount_fields and money(m[1]) is None:
                    continue
                candidates=fields.setdefault(field,[])
                if not any(c["value"]==m[1] for c in candidates) and len(candidates)<20:
                    candidates.append({"value":m[1],"page":n,"quote":text[:400],"source":src,"rule":"automatic_explicit_label"})
            # Spatial pair: label item followed by value item (separate text_items, adjacent vertically)
            if field not in _amount_fields:
                continue
            positioned=[]
            for i,x in enumerate(p.get("text_items") or []):
                if not isinstance(x,dict):
                    continue
                try:
                    positioned.append((i,str(x.get("text","")),float(x["x"]),float(x["y"]),float(x.get("height",12))))
                except (KeyError,ValueError,TypeError):
                    continue
            amt_rx=re.compile(r"^(?:[A-Z]{3}\s+)?(-?[\d,]+\.\d{2})$")
            for i,t,x,y,h in positioned:
                if not label_rx.fullmatch(t):
                    continue
                # Find value item: same x-column ±20% page-width, within 1.5× label height below, or same row ±h
                page_w=p.get("width",595) or 595
                for j,v,x2,y2,h2 in positioned:
                    if j==i:
                        continue
                    dx=abs(x2-x)
                    dy=y2-y
                    if dx>page_w*0.08 or not (-h<=dy<=max(h*2,30)):
                        continue
                    am=amt_rx.fullmatch(v.strip())
                    if not am or money(am[1]) is None:
                        continue
                    candidates=fields.setdefault(field,[])
                    quote=f"{t} {v}"
                    if not any(c["value"]==am[1] for c in candidates) and len(candidates)<20:
                        candidates.append({"value":am[1],"page":n,"quote":quote[:400],
                                           "source":{"page":n,"kind":"spatial_pair","label_index":i,"value_index":j},
                                           "rule":"automatic_spatial_label_value"})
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
        if item["kind"] not in ("text","line","block") or not t.strip() or len(t)>180 or not rx.search(t) or t in seen:
            continue
        index.expose(item["id"])
        seen.add(t)
        out.append({"id":item["id"],"text":t,"page":item["page"]})
        if len(out)>=14:
            break
    return out

def suggestions(metadata,analysis):
    """Promote agent selections to metadata candidates.

    Python applies only structural/factual guards here — the agent already
    performed semantic validation via validate_candidate / reject_candidate.
    Removed gates: SUFFIX check on parties, LABELS check on amounts,
    is_table_cell check on dates. Agent owns those decisions.
    """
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
        # Factual normalization only — not semantic gatekeeping
        if field=="document_date":
            value=iso(value)
            if value is None:
                continue
        elif field=="currency":
            # Currency must be a known ISO code (factual list, not heuristic)
            if value not in CURRENCIES:
                continue
        elif field in ("balance_due","total","subtotal","tax"):
            # Numeric fields must parse as money (structural check)
            if money(value) is None:
                continue
        # Dedup
        existing=fields.setdefault(field,[])
        if any(c["value"].casefold()==value.casefold() for c in existing):
            continue
        e=selected["evidence"]
        candidate={"value":value,"page":e["page"],"quote":e["text"],
                   "source":{"kind":"agent_evidence","id":e["id"],"page":e["page"]},
                   "rule":"automatic_agent_suggestion","evidence":[e]}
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
