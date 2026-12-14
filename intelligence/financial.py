"""Exact Decimal arithmetic; values are never inferred from balances."""
import re
from decimal import Decimal, InvalidOperation
from .semantic import clean


def money(text):
    s = clean(text)
    if not s:
        return None
    neg = s.startswith("(") and s.endswith(")")
    if neg:
        s=s[1:-1]
    s=s.removeprefix("$").strip()
    if not re.fullmatch(r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)\.\d{2}",s):
        return None
    try:
        v=Decimal(s.replace(",",""))
        return -v if neg else v
    except InvalidOperation:
        return None


def amount(row,role):
    cell=row["fields"].get(role)
    return money(cell["text"]) if cell else None


def validate(rows):
    previous=None
    checks=[]
    opening=None
    debit=Decimal(0)
    credit=Decimal(0)
    for row in rows:
        fields=row["fields"]
        activity=fields.get("activity",{}).get("text","").casefold()
        bal=amount(row,"balance")
        d=amount(row,"invoice_amount")
        c=amount(row,"payment")
        invalid=any(fields.get(k) and clean(fields[k]["text"]) and v is None
                    for k,v in (("invoice_amount",d),("payment",c),("balance",bal)))
        if bal is None or invalid:
            checks.append({"row_id":row["id"],"status":"unverifiable"})
            previous=None
            continue
        if previous is None:
            if "opening balance" in activity and not d and not c and opening is None:
                opening=bal
            else:
                checks.append({"row_id":row["id"],"status":"no_prior_balance"})
        elif d is None and c is None:
            checks.append({"row_id":row["id"],"status":"unverifiable"})
        else:
            expected=previous+(d or Decimal(0))-(c or Decimal(0))
            checks.append({"row_id":row["id"],"status":"pass" if expected==bal else "mismatch",
                           "expected":str(expected),"observed":str(bal),"difference":str(bal-expected)})
            debit+=d or Decimal(0)
            credit+=c or Decimal(0)
        previous=bal
    failures=sum(c["status"]=="mismatch" for c in checks)
    passed=sum(c["status"]=="pass" for c in checks)
    unresolved=len(checks)-passed-failures
    return {"passed":passed,"mismatches":failures,"unverifiable":unresolved,"checks":checks,
            "opening_balance":str(opening) if opening is not None else None,
            "closing_balance":str(previous) if previous is not None else None,
            "checked_invoice_amount":str(debit),"checked_payments":str(credit),
            "status":"consistent" if passed and not failures and not unresolved and opening is not None else "review"}


def summary_checks(pages, statements):
    """Check explicitly labeled overdue/current/total summary rows, not arbitrary sums."""
    output=[]
    for page in pages:
        for table in page["tables"]:
            by_row={}
            for c in table["cells"]:
                by_row.setdefault(c["row"],[]).append(c)
            for ri,cells in by_row.items():
                roles={}
                for c in cells:
                    t=clean(c["text"]).casefold()
                    if t in ("overdue","current"):
                        roles[t]=c["cell"]
                    elif re.fullmatch(r"total(?: [a-z]{3})? due|total amount due",t):
                        roles["total"]=c["cell"]
                if set(roles)!={"overdue","current","total"} or len(set(roles.values()))!=3:
                    continue
                next_row={c["cell"]:c for c in by_row.get(ri+1,[])}
                values={k:money(next_row.get(i,{}).get("text")) for k,i in roles.items()}
                if any(v is None for v in values.values()):
                    continue
                expected=values["overdue"]+values["current"]
                row={"block_id":table["block_id"],"page":page["page"],"row":ri+1,
                     "source_cells":roles,"values":{k:str(v) for k,v in values.items()},
                     "sum_status":"pass" if expected==values["total"] else "mismatch"}
                if len(statements)==1:
                    closing=statements[0]["validation"]["closing_balance"]
                    if closing is not None:
                        row["closing_balance_status"]="pass" if Decimal(closing)==values["total"] else "mismatch"
                output.append(row)
    return output
