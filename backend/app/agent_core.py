"""Read-only evidence tools. No model, database or OCR dependency."""
import json
import re
import math
from decimal import Decimal, InvalidOperation

VERSION = 8
SCHEMAS = {
    "statement": ("supplier", "customer", "currency", "document_date", "period_start", "period_end", "balance_due", "opening_balance", "total_invoiced", "total_paid"),
    "invoice": ("supplier", "customer", "currency", "document_date", "invoice_number", "purchase_order_number", "due_date", "subtotal", "tax", "tax_rate", "total", "payment_terms"),
    "credit_note": ("supplier", "customer", "currency", "document_date", "credit_note_number", "reference", "subtotal", "tax", "total", "reason"),
    "purchase_order": ("supplier", "customer", "currency", "document_date", "purchase_order_number", "total", "delivery_date", "payment_terms"),
    "receipt": ("supplier", "currency", "document_date", "total", "tax", "receipt_number", "payment_method"),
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
        # Vision correction — set by agent_graph when provider supports vision
        self.vision_fn = None   # callable(prompt, image_b64) -> str
        self.pdf_path = None    # original PDF path for region rendering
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
        # Document type unknown — agent will call classify_document tool.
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
            out = []
            for r in self.spatial.get("regions", [])[:20]:
                entry = {"id": r["id"], "page": r["page"], "bbox": r["bbox"], "kind": r["kind"]}
                # Include linked candidate IDs so the model can go straight to the right tool.
                linked = [t["id"] for t in self.reconstructions.values() if t.get("region_id") == r["id"]]
                if linked:
                    entry["candidate_ids"] = linked
                    entry["note"] = "Use reconstruct_table or validate_table with a candidate_id; use repair_table_region with this region id"
                else:
                    entry["note"] = "No candidate yet — call repair_table_region with this region_id to generate one"
                out.append(entry)
            return out
        if name == "inspect_region" and set(args) == {"region_id"} and isinstance(args.get("region_id"), str):
            rid = args["region_id"]
            r = next((r for r in self.spatial.get("regions", []) if r["id"] == rid), None)
            if r is None:
                return {"error": "Unknown region_id", "valid_region_ids": [r["id"] for r in self.spatial.get("regions", [])[:8]]}
            linked = [t["id"] for t in self.reconstructions.values() if t.get("region_id") == rid]
            items_in_region = [
                {"id": eid, "text": item["text"][:120], "bbox": item["bbox"], "kind": item["kind"]}
                for eid, item in self.items.items()
                if item.get("bbox") and item.get("page") == r["page"]
                and item["bbox"][0] >= r["bbox"][0] - 2 and item["bbox"][1] >= r["bbox"][1] - 2
                and item["bbox"][2] <= r["bbox"][2] + 2 and item["bbox"][3] <= r["bbox"][3] + 2
            ][:24]
            return {
                "region_id": rid, "page": r["page"], "bbox": r["bbox"], "kind": r["kind"],
                "candidate_ids": linked,
                "evidence_sample": items_in_region,
                "repair_tools": ["repair_table_region (geometry|alignment|ocr)"],
            }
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
            if not isinstance(tid, str):
                raise ValueError("table_id must be a string")
            if tid not in self.reconstructions:
                raise ValueError(json.dumps({
                    "error": "Unknown reconstruction candidate ID",
                    "supplied_id": tid,
                    "valid_candidate_ids": list(self.reconstructions.keys())[:8],
                    "note": "Call reconstruct_table first to inspect the candidate, then submit_table with the same table_id",
                }))
            if tid not in self.inspected_reconstructions:
                raise ValueError(json.dumps({
                    "error": "Candidate not yet inspected — call reconstruct_table first",
                    "supplied_id": tid,
                    "note": "Call reconstruct_table first to inspect the candidate, then submit_table with the same table_id",
                }))
            t = self.reconstructions[tid]
            if tid not in self.selected_tables:
                self.selected_tables.append(tid)
            return {"table_id": tid, "status": "model_selected_candidate", "review_required": t["review_required"]}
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
            tid = args["table_id"]
            offset = args.get("offset", 0)
            t = self.tables.get(tid)
            if t is not None and type(offset) is int and 0 <= offset <= len(t["rows"]):
                return {"id": t["id"], "header": [self.expose(i) for i in t["header"][:24]],
                        "rows": [[self.expose(i) for i in row[:24]] for row in t["rows"][offset:offset+4]], "row_count": len(t["rows"]), "offset": offset}
            # Model passed a region_id or partial ID — resolve it to a valid candidate.
            # Return a structured correction so the model can retry with the right ID.
            candidate_match = self.reconstructions.get(tid)
            if candidate_match is None:
                # Try resolving a bare region ID to any candidate whose region_id matches.
                candidate_match = next(
                    (t for t in self.reconstructions.values() if t.get("region_id") == tid),
                    None,
                )
            if candidate_match is not None:
                valid_candidate_id = candidate_match["id"]
                raise ValueError(json.dumps({
                    "error": "inspect_table requires an original native table ID; the ID you supplied is a region or reconstruction candidate ID",
                    "supplied_id": tid,
                    "correction": {
                        "tool": "reconstruct_table",
                        "table_id": valid_candidate_id,
                        "note": "Use reconstruct_table or validate_table with this candidate ID, or repair_table_region with the region_id below",
                    },
                    "region_id": candidate_match.get("region_id"),
                    "native_table_ids": list(self.tables.keys())[:8],
                }))
            # ID not found anywhere — return allowed IDs so model can self-correct.
            raise ValueError(json.dumps({
                "error": "Unknown table_id",
                "supplied_id": tid,
                "native_table_ids": list(self.tables.keys())[:8],
                "reconstruction_candidate_ids": list(self.reconstructions.keys())[:8],
                "note": "Use list_table_regions to see region IDs, list_tables for native IDs, or reconstruct_table/validate_table for candidate IDs",
            }))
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
        if name == "inspect_reconstruction_rows" and set(args) <= {"table_id", "offset"} and isinstance(args.get("table_id"), str):
            tid = args["table_id"]
            offset = args.get("offset", 0)
            t = self.reconstructions.get(tid) if isinstance(tid, str) else None
            if t is None:
                raise ValueError(json.dumps({
                    "error": "Unknown reconstruction candidate ID",
                    "valid_candidate_ids": list(self.reconstructions.keys())[:8],
                }))
            if not isinstance(offset, int) or offset < 0:
                offset = 0
            self.inspected_reconstructions.add(tid)
            rows_slice = t.get("rows", [])[offset:offset + 6]
            return {
                "table_id": tid,
                "columns": [c.get("role", f"col{i}") for i, c in enumerate(t.get("columns", []))],
                "row_count": len(t.get("rows", [])),
                "offset": offset,
                "rows": [[{"text": c.get("text", "")[:100], "bbox": c.get("bbox"),
                           "evidence_count": len(c.get("evidence", []))}
                          for c in row] for row in rows_slice],
                "unassigned_count": sum(len(u.get("items", [])) for u in t.get("unassigned", [])),
            }
        # ------------------------------------------------------------------ #
        # Agent-authoritative semantic tools                                 #
        # ------------------------------------------------------------------ #
        if name == "classify_document" and isinstance(args.get("document_type"), str):
            dt = args["document_type"].strip().lower().replace(" ", "_")
            if dt not in SCHEMAS:
                raise ValueError(f"Unknown document_type. Valid: {list(SCHEMAS)}")
            self.metadata["document_type"] = dt
            # Rebuild allowed_fields for the new schema
            if self.allowed_fields is not None:
                from .agent_improvement import REQUIRED
                self.allowed_fields = set(REQUIRED.get(dt, REQUIRED["unknown"]))
            return {"document_type": dt, "schema_fields": list(SCHEMAS[dt]),
                    "status": "classification_set",
                    "note": "Schema updated. Proceed to extract fields for this document type."}

        if name == "validate_candidate" and set(args) == {"field", "id"}:
            eid = args["id"]
            item = self.items.get(eid)
            if item is None:
                # Try exposing first if it exists but is not yet exposed
                raise ValueError(f"Unknown evidence id: {eid}. Use find_text to locate the item first.")
            self.expose(eid)
            text = item.get("text", "")
            result = {
                "id": eid, "text": text,
                "field": args["field"],
                "kind": item.get("kind"),
                "page": item.get("page"),
                "bbox": item.get("bbox"),
            }
            if args["field"] == "document_date":
                from .metadata import iso
                result["parsed_date"] = iso(text)
                result["is_table_cell"] = item.get("kind") in ("table_cell", "derived_cell", "derived_word")
            # Nearby items within ±20 units vertically for layout context
            b = item.get("bbox")
            if b and item.get("page"):
                nearby = [
                    {"id": k, "text": v["text"][:60], "kind": v["kind"], "bbox": v.get("bbox")}
                    for k, v in self.items.items()
                    if v["page"] == item["page"] and v.get("bbox")
                    and abs(v["bbox"][1] - b[1]) < 20 and k != eid
                    and v["text"].strip()
                ][:6]
                result["nearby_items"] = nearby
            return result

        if name == "reject_candidate" and isinstance(args.get("field"), str) and isinstance(args.get("value"), str):
            field = args["field"]
            value = args["value"]
            reason = args.get("reason", "")
            fields = self.metadata.get("fields", {})
            before = len(fields.get(field, []))
            fields[field] = [c for c in fields.get(field, [])
                             if c.get("value", "").casefold() != value.casefold()]
            removed = before - len(fields.get(field, []))
            return {"field": field, "value": value, "removed": removed, "reason": reason,
                    "note": f"Removed {removed} candidate(s). Remaining: {len(fields.get(field, []))}."}

        # ------------------------------------------------------------------ #
        # bbox-aware structural validation and auto-correction tools         #
        # ------------------------------------------------------------------ #
        if name == "verify_column_assignments" and set(args) == {"table_id"}:
            tid = args["table_id"]
            t = self.reconstructions.get(tid) if isinstance(tid, str) else None
            if t is None:
                raise ValueError("Unknown table_id")
            cols = t.get("columns", [])
            cuts = [cols[0]["left"]] + [c["right"] for c in cols] if cols else []
            correct = borderline = unassigned_count = 0
            per_col = [0] * len(cols)
            BORDER_TOL = 10.0
            overlapping_tokens = []
            for row_idx, row in enumerate([t.get("header", [])] + t.get("rows", [])):
                for ci, cell_obj in enumerate(row):
                    for ev in cell_obj.get("evidence", []):
                        b = ev.get("bbox")
                        if not b:
                            unassigned_count += 1
                            continue
                        bx0, bx1 = float(b[0]), float(b[2])
                        cx = (bx0 + bx1) / 2.0
                        col_l = cols[ci]["left"] if ci < len(cols) else None
                        col_r = cols[ci]["right"] if ci < len(cols) else None
                        if col_l is None:
                            unassigned_count += 1
                            continue
                        in_col = col_l <= cx < col_r
                        near_cut = any(abs(cx - x) <= BORDER_TOL for x in cuts)
                        # Detect bbox physically straddling a column cut line.
                        crossed = [x for x in cuts if bx0 < x < bx1]
                        if crossed:
                            overlap_width = min(bx1, col_r) - max(bx0, col_l) if in_col else 0.0
                            neighbor_ci = ci + 1 if cx < crossed[0] else ci - 1
                            overlapping_tokens.append({
                                "row": row_idx,
                                "col": ci,
                                "text": ev.get("text", "")[:40],
                                "bbox": [round(bx0, 1), round(b[1], 1), round(bx1, 1), round(b[3], 1)],
                                "crossed_cuts": [round(x, 1) for x in crossed],
                                "center_x": round(cx, 1),
                                "assigned_col": ci,
                                "neighbor_col": neighbor_ci,
                                "overlap_px": round(min(bx1, crossed[0]) - max(bx0, col_l), 1) if crossed else 0.0,
                            })
                        if near_cut:
                            borderline += 1
                        elif in_col:
                            correct += 1
                            per_col[ci] += 1
                        else:
                            unassigned_count += 1
            for u in t.get("unassigned", []):
                unassigned_count += len(u.get("items", []))
            overlap_by_pair = {}
            for ot in overlapping_tokens:
                pair = (ot["assigned_col"], ot["neighbor_col"])
                if pair not in overlap_by_pair:
                    overlap_by_pair[pair] = {"col_pair": list(pair), "count": 0, "total_overlap_px": 0.0, "sample_texts": []}
                overlap_by_pair[pair]["count"] += 1
                overlap_by_pair[pair]["total_overlap_px"] += ot["overlap_px"]
                if len(overlap_by_pair[pair]["sample_texts"]) < 3:
                    overlap_by_pair[pair]["sample_texts"].append(ot["text"])
            overlap_summary = []
            for v in overlap_by_pair.values():
                v["avg_overlap_px"] = round(v["total_overlap_px"] / v["count"], 1) if v["count"] else 0.0
                v.pop("total_overlap_px")
                overlap_summary.append(v)
            return {"table_id": tid, "cuts": cuts, "column_count": len(cols),
                    "correct": correct, "borderline": borderline,
                    "unassigned": unassigned_count, "per_column": per_col,
                    "overlap_count": len(overlapping_tokens),
                    "overlap_summary": overlap_summary,
                    "overlapping_tokens": overlapping_tokens[:20]}

        if name == "suggest_column_cuts" and set(args) == {"table_id"}:
            tid = args["table_id"]
            t = self.reconstructions.get(tid) if isinstance(tid, str) else None
            if t is None:
                raise ValueError("Unknown table_id")
            # Collect all token center_x values from evidence.
            xs = []
            for row in [t.get("header", [])] + t.get("rows", []):
                for cell_obj in row:
                    for ev in cell_obj.get("evidence", []):
                        b = ev.get("bbox")
                        if b:
                            bx0, bx1 = float(b[0]), float(b[2])
                            xs.append((bx0 + bx1) / 2.0)
                            if bx1 - bx0 > 4:
                                xs.append(bx0 + 1.0)
                                xs.append(bx1 - 1.0)
            for u in t.get("unassigned", []):
                for cell_obj in u.get("items", []):
                    for ev in cell_obj.get("evidence", []):
                        b = ev.get("bbox")
                        if b:
                            bx0, bx1 = float(b[0]), float(b[2])
                            xs.append((bx0 + bx1) / 2.0)
                            if bx1 - bx0 > 4:
                                xs.append(bx0 + 1.0)
                                xs.append(bx1 - 1.0)
            if not xs:
                return {"table_id": tid, "suggested_cuts": [], "note": "no tokens found"}
            xs.sort()
            bbox_t = t.get("bbox", [0, 0, 0, 0])
            left_edge, right_edge = float(bbox_t[0]), float(bbox_t[2])
            # Find gaps: bins of width ~4 units, detect valleys with zero density.
            BIN = 4.0
            n_bins = max(1, int((right_edge - left_edge) / BIN) + 1)
            counts = [0] * n_bins
            for x in xs:
                bi = int((x - left_edge) / BIN)
                bi = max(0, min(n_bins - 1, bi))
                counts[bi] += 1
            # A gap bin has zero tokens; midpoint of contiguous gap runs is a cut.
            suggested = [left_edge]
            i = 0
            while i < n_bins:
                if counts[i] == 0:
                    j = i
                    while j < n_bins and counts[j] == 0:
                        j += 1
                    mid = left_edge + BIN * ((i + j) / 2.0)
                    suggested.append(round(mid, 2))
                    i = j
                else:
                    i += 1
            suggested.append(right_edge)
            # Remove duplicate / near-identical cuts.
            deduped = [suggested[0]]
            for v in suggested[1:]:
                if v - deduped[-1] >= 6.0:
                    deduped.append(v)
            return {"table_id": tid, "token_count": len(xs),
                    "suggested_cuts": deduped,
                    "note": "gaps in center_x distribution; verify visually before applying"}

        if name == "apply_column_correction" and set(args) == {"table_id", "cuts"}:
            tid = args["table_id"]
            new_cuts = args["cuts"]
            t = self.reconstructions.get(tid) if isinstance(tid, str) else None
            if t is None:
                raise ValueError("Unknown table_id")
            if not isinstance(new_cuts, list) or len(new_cuts) < 3:
                raise ValueError("cuts must be a list of at least 3 floats")
            try:
                from .universal_layout import rerun_with_cuts
                new_rec = rerun_with_cuts(t, new_cuts)
            except Exception as exc:
                return {"error": str(exc), "table_id": tid}
            # Register the new candidate into the live spatial store.
            spatial_tables = self.spatial.setdefault("tables", [])
            # Replace any previous corrected candidate for the same region.
            rid = new_rec.get("region_id")
            spatial_tables[:] = [r for r in spatial_tables
                                  if not (r.get("region_id") == rid and r["id"].endswith(":corrected"))]
            spatial_tables.append(new_rec)
            self.refresh_reconstructions()
            return {"new_table_id": new_rec["id"], "columns": len(new_rec["columns"]),
                    "rows": len(new_rec["rows"]), "issues": new_rec.get("issues", []),
                    "unassigned": sum(len(u["items"]) for u in new_rec.get("unassigned", []))}

        if name == "detect_row_issues" and set(args) == {"table_id"}:
            tid = args["table_id"]
            t = self.reconstructions.get(tid) if isinstance(tid, str) else None
            if t is None:
                raise ValueError("Unknown table_id")
            n_cols = len(t.get("columns", []))
            issues = []
            multiline_rows = []
            sparse_rows = []
            sep_candidates = []
            ROW_TRESHOLD = max(1, int(n_cols * 0.6))
            for ri, row in enumerate(t.get("rows", [])):
                # Multi-line: row contains tokens whose baselines differ by > median height.
                all_ev = [ev for cell_obj in row for ev in cell_obj.get("evidence", []) if ev.get("bbox")]
                if all_ev:
                    baselines = sorted({round(ev["bbox"][3], 1) for ev in all_ev})
                    if len(baselines) >= 2 and (baselines[-1] - baselines[0]) > 6.0:
                        multiline_rows.append({"row": ri, "distinct_baselines": len(baselines),
                                               "baseline_spread": round(baselines[-1] - baselines[0], 2)})
                # Sparse: fewer filled cells than threshold.
                filled = sum(bool(cell_obj.get("text", "").strip()) for cell_obj in row)
                if n_cols >= 3 and filled < ROW_TRESHOLD:
                    sparse_rows.append({"row": ri, "filled": filled, "of": n_cols})
                # Separator candidate: single token spanning most of the table width.
                if len(all_ev) == 1:
                    b = all_ev[0]["bbox"]
                    bbox_t = t.get("bbox", [0, 0, 9999, 9999])
                    span = (b[2] - b[0]) / max(1.0, float(bbox_t[2]) - float(bbox_t[0]))
                    if span > 0.6:
                        sep_candidates.append({"row": ri, "text": row[0].get("text", "")[:60],
                                               "span_ratio": round(span, 3)})
            rb = t.get("row_bounds") or []
            actual = len(t.get("rows", []))
            if rb:
                expected = len(rb)
            else:
                all_ev_flat = [ev for row in t.get("rows", []) for c in row for ev in c.get("evidence", []) if ev.get("bbox")]
                if all_ev_flat and t.get("bbox") and actual > 0:
                    row_heights = [ev["bbox"][3] - ev["bbox"][1] for ev in all_ev_flat if ev["bbox"][3] > ev["bbox"][1]]
                    median_h = sorted(row_heights)[len(row_heights) // 2] if row_heights else None
                    table_h = float(t["bbox"][3]) - float(t["bbox"][1])
                    expected = max(actual, round(table_h / median_h)) if median_h and median_h > 0 else None
                else:
                    expected = None
            if multiline_rows:
                issues.append("multiline_rows")
            if sparse_rows:
                issues.append("sparse_rows")
            if sep_candidates:
                issues.append("possible_separator_rows")
            return {"table_id": tid, "row_count": actual,
                    "expected_row_count": expected,
                    "multiline_rows": multiline_rows[:10],
                    "sparse_rows": sparse_rows[:10],
                    "separator_candidates": sep_candidates[:10],
                    "issues": issues}

        if name == "verify_cell_visual" and set(args) == {"region_id"} and isinstance(args.get("region_id"), str):
            rid = args["region_id"]
            if self.vision_fn is None or self.pdf_path is None:
                return {"error": "Vision correction not available for this provider or session"}
            r = next((r for r in self.spatial.get("regions", []) if r["id"] == rid), None)
            if r is None:
                return {"error": "Unknown region_id", "valid_region_ids": [x["id"] for x in self.spatial.get("regions", [])[:8]]}
            # Get best available candidate for this region to show current OCR text
            candidate = next((t for t in self.reconstructions.values() if t.get("region_id") == rid), None)
            ocr_rows = []
            if candidate:
                for row in candidate.get("rows", [])[:20]:
                    ocr_rows.append([c.get("text", "") for c in row])
            try:
                from .pdf_region_crop import crop_region_b64
                image_b64 = crop_region_b64(self.pdf_path, r["page"], r["bbox"])
            except Exception as exc:
                return {"error": "Region render failed: " + str(exc)}
            ocr_text = "\n".join(" | ".join(row) for row in ocr_rows) if ocr_rows else "(no OCR candidate yet)"
            prompt = (
                "You are verifying OCR output for a table region extracted from a financial document.\n"
                "Below is the OCR-extracted text for this region (columns separated by |):\n\n"
                + ocr_text + "\n\n"
                "Look at the image carefully. For each row, correct any OCR errors you find "
                "(wrong characters, merged words, missing spaces, transposed digits). "
                "Return ONLY the corrected table rows in the same format: one row per line, columns separated by |. "
                "If a row looks correct, return it unchanged. Do not add commentary or extra rows."
            )
            try:
                corrected_text = self.vision_fn(prompt, image_b64)
            except Exception as exc:
                return {"error": "Vision call failed: " + str(exc)}
            # Parse corrected rows back into structured output
            corrected_rows = []
            for line in corrected_text.strip().splitlines():
                cols = [c.strip() for c in line.split("|")]
                if any(cols):
                    corrected_rows.append(cols)
            return {
                "region_id": rid,
                "page": r["page"],
                "ocr_row_count": len(ocr_rows),
                "corrected_row_count": len(corrected_rows),
                "corrected_rows": corrected_rows[:40],
                "status": "vision_corrected",
                "note": "These are vision-corrected suggestions. Use submit_table with the original candidate ID to display the reconstructed table; corrected text is advisory.",
            }

        raise ValueError("Unknown tool, invalid arguments or unexposed evidence")
