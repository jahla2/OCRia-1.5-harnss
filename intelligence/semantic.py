"""Semantic labels and formatting normalization; raw evidence remains in native.json."""
import re
import unicodedata
from html import unescape

ALIASES = {
    "date": {"date", "transaction date", "posting date", "invoice date"},
    "activity": {"activity", "description", "transaction", "details", "particulars", "transaction description"},
    "reference": {"reference", "ref", "invoice no", "invoice number", "reference number"},
    "due_date": {"due date", "payment due date"},
    "invoice_amount": {"invoice amount", "debit", "debits", "charges", "charge"},
    "payment": {"payment", "payments", "credit", "credits", "receipts"},
    "balance": {"balance", "running balance", "account balance", "balance nzd", "balance usd", "balance aud", "balance gbp", "balance eur"},
    "quantity": {"quantity", "qty"},
    "unit_price": {"unit price", "rate", "price"},
    "amount": {"amount", "total", "line total", "net amount"},
}
MONEY_ROLES = {"invoice_amount", "payment", "balance", "unit_price", "amount"}
REQUIRED = {"date", "activity", "invoice_amount", "payment", "balance"}
DATE = r"(?:\d{1,2}[ /.-][A-Za-z]{3,9}[ /.-]\d{2,4}|\d{4}-\d{2}-\d{2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4})"
DATE_START = re.compile(r"^("+DATE+r")\b(?:\s+(.+))?$",re.I)
# Restrict splits to explicit transaction markers, not arbitrary embedded dates.
TX_START = re.compile(r"(?<!\w)("+DATE+r")\s+(?=(?:payment|invoice|credit note|debit note|opening balance|closing balance)\b)",re.I)


def clean(value):
    text = re.sub(r"</?(?:u|b|i|s|strong|em|sup|sub|span)(?:\s+[^<>]*)?>", "", str(value or ""), flags=re.I)
    text = re.sub(r"<br\s*/?>", " ", text, flags=re.I)
    return " ".join(unicodedata.normalize("NFKC",unescape(text)).split())


def label(value):
    t = clean(value).casefold().strip(" :.#")
    for role, names in ALIASES.items():
        if t in names:
            return role
    return None


def header_candidate(cells):
    by_row = {}
    for c in cells:
        by_row.setdefault(c["row"], []).append(c)
    for row, group in sorted(by_row.items())[:3]:
        tagged = [(label(c["text"]),c) for c in group if clean(c["text"])]
        roles = [r for r,c in tagged if r]
        if len(roles)>=3 and len(set(roles))==len(roles) and len(roles)==len(tagged):
            return row, tagged
    return None, []


def split_transactions(text):
    t = clean(text)
    starts = list(TX_START.finditer(t))
    if not starts or starts[0].start()!=0:
        return []
    return [(m.group(1), t[m.end():starts[i+1].start() if i+1<len(starts) else len(t)].strip())
            for i,m in enumerate(starts)]
