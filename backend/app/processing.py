"""Reusable local OCR and analysis services. CLI harness remains compatible."""
import hashlib
import json
from pathlib import Path
from harness import ROOT, FEATURES, base_args, invoke, read_json, write_json, file_hash
from document_agent import analyze,DEFAULTS
from .db import dump
from intelligence.exports import export_csv


def configuration(store,session_id,mode="rules"):
    cfg=read_json(ROOT/"config.json")
    profiles=cfg.pop("profiles")
    cfg.update(profiles["agent_fast"])
    cfg["extract_blocks"]=True
    cfg["agent"]={**DEFAULTS,**cfg.get("agent",{}),"enabled":True,"mode":mode,
                  "memory_db":str(store.memory),"scope":session_id}
    return cfg


def verify_native(native,limit):
    pages=native.get("pages")
    if not isinstance(pages,list) or not pages or native.get("page_errors"):
        raise ValueError("Empty or partial OCR output")
    numbers=[p.get("page") for p in pages]
    if numbers!=list(range(1,len(pages)+1)):
        raise ValueError("Page sequence incomplete")
    if len(pages)>=limit:
        raise ValueError("Page limit reached; completeness is not established")
    if any(not isinstance(p.get("text_items"),list) for p in pages):
        raise ValueError("Missing native page text items")


def parse_document(source,cfg,out):
    """Execute the same documented CLI flags as the tested fast harness."""
    native=out/"native.json"
    pending=out/"native.pending.json"
    pending.unlink(missing_ok=True)
    args=base_args(source,cfg,None)+["--format","json","-o",pending]
    args += [flag for key,flag in FEATURES.items() if cfg.get(key)]
    elapsed=invoke(args,cfg,out/"parse.log")
    verify_native(read_json(pending),cfg["max_pages"])
    pending.replace(native)
    return elapsed


class Processing:
    def __init__(self,store,parser=parse_document):
        self.store=store
        self.parser=parser

    def ocr(self,jid):
        job=self.store.job(jid)
        doc=self.store.document(job["document_id"])
        cfg=json.loads(job["config_json"])
        source=self.store.original(doc["id"])
        out=self.store.artifacts(jid)
        if file_hash(source)!=doc["sha256"]:
            raise ValueError("Original file hash changed")
        marker=out/"ocr_ready.json"
        if marker.is_file():
            meta=read_json(marker)
            if meta["source_sha256"]!=doc["sha256"] or file_hash(out/"native.json")!=meta["native_sha256"]:
                raise ValueError("OCR artifact identity changed")
            verify_native(read_json(out/"native.json"),cfg["max_pages"])
            return meta
        elapsed=self.parser(source,cfg,out)
        verify_native(read_json(out/"native.json"),cfg["max_pages"])
        meta={"source_sha256":doc["sha256"],"native_sha256":file_hash(out/"native.json"),"ocr_seconds":elapsed}
        write_json(marker,meta)
        return meta

    def intelligence(self,jid):
        from .db import Missing
        out=self.store.artifacts(jid)
        meta=read_json(out/"ocr_ready.json")
        if file_hash(out/"native.json")!=meta["native_sha256"]:
            raise ValueError("Native artifact changed")
        try:
            existing=self.store.result(jid)
        except Missing:
            existing=None
        if existing:
            if existing["native_sha256"]!=meta["native_sha256"]:
                raise ValueError("Result provenance changed")
            return existing["revision_hash"]
        job=self.store.job(jid)
        cfg=json.loads(job["config_json"])
        native=read_json(out/"native.json")
        result=analyze(native,cfg["agent"])
        canonical=result["canonical"]
        revision=hashlib.sha256(dump(canonical).encode("utf-8")).hexdigest()
        write_json(out/"intelligent.json",result)
        write_json(out/"canonical.json",canonical)
        export_csv(out/"transactions.csv",canonical)
        self.store.save_result(jid,revision,meta["native_sha256"],canonical,
                               {"ocr_seconds":meta["ocr_seconds"],"agent_seconds":result["agent_seconds"],
                                "parsed_pages":len(native["pages"]),"ai_status":result["ai"]["status"]})
        return revision
