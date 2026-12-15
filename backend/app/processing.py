"""Reusable local OCR and analysis services. CLI harness remains compatible."""
import hashlib
import json
import uuid
from pathlib import Path
from pypdf import PdfReader
from harness import ROOT, FEATURES, base_args, invoke, read_json, write_json, file_hash
from document_agent import analyze,DEFAULTS
from .db import dump
from intelligence.exports import export_csv


def configuration(store,session_id,mode="rules",document_id=None):
    cfg=read_json(ROOT/"config.json")
    profiles=cfg.pop("profiles")
    cfg.update(profiles["studio_full"])
    cfg["studio_profile"]="studio_full"
    cfg["extract_blocks"]=True
    cfg["agent"]={**DEFAULTS,**cfg.get("agent",{}),"enabled":True,"mode":mode,
                  "memory_db":str(store.memory),"scope":document_id or session_id}
    return cfg


def expected_pages(source,limit):
    with source.open("rb") as stream:
        reader=PdfReader(stream,strict=False)
        if reader.is_encrypted:
            raise ValueError("Encrypted PDFs are unsupported")
        count=len(reader.pages)
    if not 1<=count<=limit:
        raise ValueError("PDF page count outside permitted limits")
    return count


def verify_native(native,limit,expected=None):
    pages=native.get("pages")
    if not isinstance(pages,list) or not pages or native.get("page_errors"):
        raise ValueError("Empty or partial OCR output")
    numbers=[p.get("page") for p in pages]
    if numbers!=list(range(1,len(pages)+1)):
        raise ValueError("Page sequence incomplete")
    if len(pages)>limit or (expected is None and len(pages)>=limit):
        raise ValueError("Page limit reached; completeness is not established")
    if expected is not None and len(pages)!=expected:
        raise ValueError("OCR page count does not match source PDF")
    if any(not isinstance(p.get("text_items"),list) for p in pages):
        raise ValueError("Missing native page text items")


def parse_document(source,cfg,out):
    """Execute the same documented CLI flags as the tested fast harness."""
    native=out/"native.json"
    pending=out/f"native.{uuid.uuid4().hex}.pending.json"
    args=base_args(source,cfg,None)+["--format","json","-o",pending]
    args += [flag for key,flag in FEATURES.items() if cfg.get(key)]
    if cfg.get("extract_images"):
        images=out/"images"
        images.mkdir(exist_ok=True)
        args += ["--image-output-dir",images.resolve()]
    try:
        elapsed=invoke(args,cfg,out/"parse.log")
        verify_native(read_json(pending),cfg["max_pages"],expected_pages(source,cfg["max_pages"]))
        pending.replace(native)
        return elapsed
    finally:
        pending.unlink(missing_ok=True)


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
        expected=expected_pages(source,cfg["max_pages"])
        marker=out/"ocr_ready.json"
        if marker.is_file():
            meta=read_json(marker)
            if meta["source_sha256"]!=doc["sha256"] or file_hash(out/"native.json")!=meta["native_sha256"]:
                raise ValueError("OCR artifact identity changed")
            verify_native(read_json(out/"native.json"),cfg["max_pages"],expected)
            return meta
        elapsed=self.parser(source,cfg,out)
        verify_native(read_json(out/"native.json"),cfg["max_pages"],expected)
        meta={"source_sha256":doc["sha256"],"native_sha256":file_hash(out/"native.json"),"ocr_seconds":elapsed,"expected_pages":expected}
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
            self.improve(jid)
            return existing["revision_hash"]
        job=self.store.job(jid)
        cfg=json.loads(job["config_json"])
        native=read_json(out/"native.json")
        # Even older queued configurations must not share memory across vendors.
        cfg["agent"]["scope"]=job["document_id"]
        result=analyze(native,cfg["agent"])
        from .metadata import extract as extract_metadata
        canonical=result["canonical"]
        revision=hashlib.sha256(dump(canonical).encode("utf-8")).hexdigest()
        write_json(out/"intelligent.json",result)
        write_json(out/"canonical.json",canonical)
        export_csv(out/"transactions.csv",canonical)
        self.store.save_result(jid,revision,meta["native_sha256"],canonical,
                               {"ocr_seconds":meta["ocr_seconds"],"agent_seconds":result["agent_seconds"],
                                "parsed_pages":len(native["pages"]),"ai_status":result["ai"]["status"]},metadata=extract_metadata(native,canonical))
        self.improve(jid,native)
        return revision

    def improve(self,jid,native=None):
        # Automatic enrichment is additive; an unavailable model cannot fail OCR.
        try:
            from .agent_service import execute
            self.store.stage(jid,"agent_enrichment")
            execute(self.store,jid,kind="automatic",native=native)
        except Exception as exc:
            with self.store.connection() as c:
                self.store.event(c,jid,"agent_analysis_deferred",{"error_code":type(exc).__name__})
