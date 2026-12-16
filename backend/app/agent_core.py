"""Read-only evidence tools. No model, database or OCR dependency."""
import re
import math
from decimal import Decimal, InvalidOperation

VERSION = 4
SCHEMAS = {
    "statement": ("supplier", "customer", "currency", "document_date", "period_start", "period_end", "balance_due"),
    "invoice": ("supplier", "customer", "currency", "document_date", "invoice_number", "due_date", "subtotal", "tax", "total"),
    "credit_note": ("supplier", "customer", "currency", "document_date", "credit_note_number", "reference", "total"),
    "purchase_order": ("supplier", "customer", "currency", "document_date", "purchase_order_number", "total"),
    "receipt": ("supplier", "currency", "document_date", "total"),
    "unknown": ("supplier", "customer", "currency", "document_date"),
}


def bbox(obj):
    if not isinstance(obj, dict):
        return None
    b = obj.get("bbox", obj)
    try:
        if isinstance(b, (list, tuple)) and len(b) == 4:
            q = list(map(float, b))
        elif all(k in b for k in ("x", "y", "width", "height")):
            x, y, w, h = (float(b[k]) for k in ("x", "y", "width", "height"))
            q = [x, y, x+w, y+h]
        else:
            q = [float(b[k]) for k in ("left", "top", "right", "bottom")]
        if all(math.isfinite(v) for v in q) and q[2] > q[0] and q[3] > q[1]:
            return q
    except (TypeError, KeyError, ValueError, OverflowError):
        pass
    return None


def money(value):
    s = str(value).strip()
    if not re.fullmatch(r"-?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d{1,2})?", s) or len(s) > 32:
        return None
    try:
        return Decimal(s.replace(",", ""))
    except InvalidOperation:
        return None


class Evidence:
    def __init__(self, native, tables, metadata, spatial=None):
        self.items = {}
        self.tables = {}
        self.metadata = metadata
        self.pages = []
        self.blocks = {}
        self.exposed = set()
        self.selected = []
        self.spatial = spatial or {}
        self.reconstructions = {t['id']: t for t in self.spatial.get('tables', [])}
        self.region_timeout = 20
        self.inspected_reconstructions = set()
        self.selected_tables = []
        self.logo_candidates = (spatial or {}).get('logo_candidates', [])
        self.allowed_fields = None
        self._search = []
        for p in native.get("pages", []):
            n = p["page"]
            self.pages.append({"page": n, "width": p.get("width"), "height": p.get("height")})
            for i, item in enumerate(p.get("text_items") or []):
                if isinstance(item, dict):
                    self.add(f"p{n}:text:{i}", n, "text", item.get("text"), bbox(item))
            for i, line in enumerate(str(p.get("text") or "").splitlines()):
                self.add(f"p{n}:line:{i}", n, "line", line)
            self.blocks[n] = []
            for i, block in enumerate(p.get("blocks") or []):
                if isinstance(block, dict):
                    eid = f"p{n}:block:{i}"
                    self.add(eid, n, str(block.get("kind") or "block"), block.get("text"), bbox(block))
                    self.blocks[n].append(eid)
        for i, image in enumerate(native.get("images") or []):
            if isinstance(image, dict) and isinstance(image.get("page"), int):
                self.add(f"p{image['page']}:image:{i}", image["page"], "image", image.get("name") or "", bbox(image))
        for table in tables.get("tables", []):
            tid, n = table["id"], table["page"]
            def ids(cells, section, row):
                out = []
                for j, c in enumerate(cells):
                    eid = f"{tid}:{section}:{row}:{j}"
                    self.add(eid, n, "table_cell", c.get("text"), bbox(c))
                    self.items[eid]["source"] = c.get("source")
                    self.items[eid]["colspan"] = c.get("colspan", 1)
                    self.items[eid]["rowspan"] = c.get("rowspan", 1)
                    out.append(eid)
                return out
            self.tables[tid] = {"id": tid, "page": n, "kind": table["kind"],
                "header": ids(table.get("header", []), "header", 0),
                "rows": [ids(row, "row", i) for i, row in enumerate(table.get("rows", []))],
                "issues": table.get("issues", [])}
        self.refresh_reconstructions()

    def refresh_reconstructions(self):
        self.reconstructions={t["id"]:t for t in self.spatial.get("tables",[])}
        self.selected_tables[:]=[i for i in self.selected_tables if i in self.reconstructions]
        for table in self.reconstructions.values():
            for row in [table["header"]]+table["rows"]+[r["items"] for r in table.get("unassigned",[])]:
                for c in row:
                    for e in c.get("evidence",[]):
                        if e["id"] not in self.items:
                            self.add(e["id"],table["page"],table.get("source_kind","derived_word"),e["text"],e["bbox"])
                            self.items[e["id"]]["source"]=e["source"]
        self._search=[(k,v["text"].casefold()) for k,v in self.items.items() if v["text"]]

    def add(self, eid, page, kind, text, box=None):
        if not isinstance(text, str):
            text = "" if text is None else str(text)
        self.items[eid] = {"id": eid, "page": page, "kind": kind, "text": text, "bbox": box}

    def expose(self, eid):
        item = self.items.get(eid)
        if item is None:
            return None
        self.exposed.add(eid)
        return {**item, "text": item["text"][:600], "truncated": len(item["text"]) > 600}

    def search(self, query, page=None, limit=8):
        q = query.strip().casefold()
        if not q:
            return []
        # Prefer precise native geometry to page-line duplicates.
        keys = (k for k, text in self._search if q in text and (page is None or self.items[k]["page"] == page))
        result = []
        for k in keys:
            result.append(self.expose(k))
            if len(result) >= limit:
                break
        return result

    def table_summary(self):
        return [{"id": t["id"], "page": t["page"], "kind": t["kind"], "rows": len(t["rows"]),
                 "headings": [self.expose(i) for i in t["header"][:32]], "issues": t["issues"]} for t in list(self.tables.values())[:20]]

    def candidates(self):
        out = {}
        for field, candidates in self.metadata.get("fields", {}).items():
            values = []
            for c in candidates[:10]:
                src, n = c.get("source", {}), c.get("page")
                ids = []
                for kind, single, multi in (("text", "text_item_index", "text_item_indices"), ("line", "line_index", "line_indices")):
                    indices = src.get(multi, [src[single]] if single in src else [])
                    ids.extend(f"p{n}:{kind}:{i}" for i in indices)
                refs = [self.expose(i) for i in dict.fromkeys(ids) if i in self.items]
                if refs:
                    values.append({"candidate": c.get("value"), "rule": c.get("rule"), "evidence": refs, "status": "suggested"})
            if values:
                out[field] = values
        return out

    def overview(self):
        typ = self.metadata.get("document_type", "unknown")
        if typ not in SCHEMAS:
            typ = "unknown"
        # Recognize a printed title when canonical classification is unknown.
        if typ == "unknown":
            titles = {v["text"].strip().casefold() for v in self.items.values() if v["page"] == 1 and v["kind"] in ("text", "line")}
            choices = [t for t in SCHEMAS if t != "unknown" and t.replace("_", " ") in titles]
            if len(choices) == 1:
                typ = choices[0]
        candidates = self.candidates()
        return {"document_type": typ, "schema_fields": list(SCHEMAS[typ]), "pages": len(self.pages),
                "evidence_count": len(self.items), "images": sum(v["kind"] == "image" for v in self.items.values()),
                "table_count": len(self.tables), "candidates": candidates,
                "fields_without_unique_candidate": [k for k in SCHEMAS[typ] if len(candidates.get(k, [])) != 1]}

    def financial(self):
        """Only assess complete explicit invoice/payment/balance columns. Advisory."""
        checks = []
        totals = []
        pattern = re.compile(r"^\s*(?:balance due|total due)\s*(?:[A-Z]{3})?\s*:?\s*([\d,]+\.\d{2})\s*$", re.I)
        for eid, item in self.items.items():
            if item["kind"] not in ("text", "line"):
                continue
            m = pattern.fullmatch(item["text"])
            if m and money(m[1]) is not None:
                totals.append((money(m[1]), eid))
        for t in self.tables.values():
            names = [" ".join(self.items[i]["text"].casefold().split()) for i in t["header"]]
            roles = []
            for nameset in ({"invoice amount"}, {"payment", "payments"}, {"balance", "balance nzd", "balance usd", "balance aud", "balance eur", "balance gbp"}):
                hits = [i for i, name in enumerate(names) if name in nameset]
                roles.append(hits[0] if len(hits) == 1 else None)
            if None in roles or not t["rows"] or t["issues"]:
                continue
            passed = 0
            amounts = []
            for row in t["rows"]:
                if len(row) != len(names) or any(self.items[i].get("colspan", 1) != 1 or self.items[i].get("rowspan", 1) != 1 for i in row):
                    break
                a, p, b = (money(self.items[row[j]]["text"]) for j in roles)
                if None in (a, p, b) or min(a, p, b) < 0:
                    break
                amounts.append(b)
                passed += int(a-p == b)
            else:
                matching = [eid for value, eid in totals if value == sum(amounts)]
                subtype = "outstanding_invoice_candidate" if len(amounts) >= 2 and passed == len(amounts) and matching and len({v for v, _ in totals}) == 1 else "undetermined"
                checks.append({"table_id": t["id"], "strategy": "invoice_minus_payment", "passed": passed,
                    "checked": len(amounts), "calculated_sum": str(sum(amounts)), "subtype": subtype,
                    "printed_total_evidence": [self.expose(i) for i in matching[:3]], "advisory_only": True})
        return checks

    def call(self, name, args):
        if not isinstance(args, dict):
            raise ValueError("Invalid arguments")
        if name == "list_table_regions" and not args:
            return [{"id":r["id"],"page":r["page"],"bbox":r["bbox"],"kind":r["kind"]} for r in self.spatial.get("regions",[])[:20]]
        if name == "repair_table_region" and set(args)=={"region_id","strategy"}:
            rid,strategy=args["region_id"],args["strategy"]
            if not isinstance(rid,str) or strategy not in ("geometry","alignment","ocr"):
                raise ValueError("Invalid region repair")
            repair=self.spatial.get("repair")
            if not callable(repair) or rid not in {r["id"] for r in self.spatial.get("regions",[])}:
                raise ValueError("Unknown region")
            result=repair(rid,strategy,self.region_timeout)
            self.refresh_reconstructions()
            return result
        if name == "validate_table" and set(args)=={"table_id"}:
            t=self.reconstructions.get(args["table_id"]) if isinstance(args["table_id"],str) else None
            if t is not None:
                seen=set();duplicates=0;count=0
                for row in [t["header"]]+t["rows"]:
                    for c in row:
                        for e in c.get("evidence",[]):
                            count+=1
                            if e["id"] in seen:duplicates+=1
                            seen.add(e["id"])
                return {"table_id":t["id"],"region_id":t.get("region_id"),"rows":len(t["rows"]),
                        "columns":len(t["columns"]),"assigned_evidence":count,"duplicate_evidence":duplicates,
                        "unassigned_count":sum(len(r["items"]) for r in t["unassigned"]),
                        "issues":t["issues"],"status":"review_required"}
        if name in ("inspect_columns", "reconstruct_table") and set(args) == {"table_id"}:
            tid = args["table_id"]
            t = self.reconstructions.get(tid) if isinstance(tid, str) else None
            if t is not None:
                self.inspected_reconstructions.add(tid)
                summary = {"table_id":tid,"page":t["page"],"role":t["role"],"columns":t["columns"],
                           "rows":len(t["rows"]),"issues":t["issues"],"status":"derived_candidate"}
                if name == "reconstruct_table":
                    summary["sample"] = [[{"text":c["text"][:100],"bbox":c["bbox"],
                                           "evidence":[self.expose(e["id"]) for e in c.get("evidence",[])[:4]]}
                                          for c in row] for row in t["rows"][:2]]
                return summary
        if name == "submit_table" and set(args) == {"table_id"}:
            tid = args["table_id"]
            if isinstance(tid,str) and tid in self.inspected_reconstructions and tid in self.reconstructions:
                t = self.reconstructions[tid]
                if tid not in self.selected_tables:
                    self.selected_tables.append(tid)
                return {"table_id":tid,"status":"model_selected_candidate","review_required":t["review_required"]}
        if name == "inspect_logo_candidates" and not args:
            return [{k:v for k,v in c.items() if k!="file"} for c in self.logo_candidates[:4]]
        if name == "inspect_document" and not args:
            return self.overview()
        if name == "list_tables" and not args:
            return self.table_summary()
        if name == "validate_financials" and not args:
            return self.financial()[:20]
        if name == "find_text" and set(args) <= {"query", "page"} and isinstance(args.get("query"), str) and 1 <= len(args["query"].strip()) <= 120:
            page = args.get("page")
            if page is not None and (type(page) is not int or page not in {p["page"] for p in self.pages}):
                raise ValueError("Invalid page")
            return self.search(args["query"], page)
        if name == "inspect_table" and set(args) <= {"table_id", "offset"} and isinstance(args.get("table_id"), str):
            t = self.tables.get(args["table_id"])
            offset = args.get("offset", 0)
            if t is not None and type(offset) is int and 0 <= offset <= len(t["rows"]):
                return {"id": t["id"], "header": [self.expose(i) for i in t["header"][:24]],
                        "rows": [[self.expose(i) for i in row[:24]] for row in t["rows"][offset:offset+4]], "row_count": len(t["rows"]), "offset": offset}
        if name == "inspect_layout" and set(args) <= {"page", "offset"} and type(args.get("page")) is int:
            page = args["page"]
            offset = args.get("offset", 0)
            if page in self.blocks and type(offset) is int and 0 <= offset <= len(self.blocks[page]):
                return {"page": page, "blocks": [self.expose(i) for i in self.blocks[page][offset:offset+12]],
                        "order": "native_block_sequence", "block_count": len(self.blocks[page]), "offset": offset}
        if name == "get_region" and set(args) == {"page", "bbox"} and type(args["page"]) is int:
            q = bbox({"bbox": args["bbox"]})
            if q and args["page"] in self.blocks:
                found = []
                for eid, item in self.items.items():
                    b = item["bbox"]
                    if item["page"] == args["page"] and b and q[0] <= b[0] and q[1] <= b[1] and q[2] >= b[2] and q[3] >= b[3]:
                        found.append(self.expose(eid))
                        if len(found) >= 12:
                            break
                return found
        if name == "read_evidence" and set(args) == {"id"} and isinstance(args["id"], str) and args["id"] in self.exposed:
            return self.expose(args["id"])
        if name == "submit_fields" and set(args) == {"fields"} and isinstance(args["fields"], list) and 1 <= len(args["fields"]) <= 8:
            previous = list(self.selected)
            try:
                results = [self.call("select_evidence", entry) for entry in args["fields"]]
            except (ValueError, TypeError, KeyError):
                self.selected[:] = previous
                raise ValueError("Batch contains invalid evidence")
            return results
        if name == "select_evidence" and set(args) in ({"field", "id"}, {"field", "id", "quote"}) and isinstance(args["field"], str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_ ]{0,63}", args["field"]) and isinstance(args["id"], str):
            eid = args["id"]
            if self.allowed_fields is not None and args["field"] not in self.allowed_fields:
                raise ValueError("Field outside automatic extraction scope")
            if eid in self.exposed and self.items[eid]["text"].strip() and len(self.items[eid]["text"]) <= 600 and len(self.selected) < 12:
                quote = args.get("quote", self.items[eid]["text"])
                if not isinstance(quote, str) or not quote.strip() or quote not in self.items[eid]["text"]:
                    raise ValueError("Selected quote must occur exactly in the evidence")
                value = {"field": args["field"], "source_value": quote, "evidence": self.expose(eid), "status": "model_selected_unverified"}
                if value not in self.selected:
                    self.selected.append(value)
                return value
        raise ValueError("Unknown tool, invalid arguments or unexposed evidence")
