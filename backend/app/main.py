"""Local-only FastAPI studio foundation. Do not expose publicly."""
import hashlib
import json
import logging
import logging.config
import os
import re
import shutil
from datetime import date
from pathlib import Path
from typing import Literal

# Configure structured agent logging — output to stdout so worker logs are readable.
logging.config.dictConfig({
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "agent": {
            "format": "%(asctime)s  %(levelname)-5s  %(message)s",
            "datefmt": "%H:%M:%S",
        }
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "agent",
            "stream": "ext://sys.stdout",
        }
    },
    "loggers": {
        "ocria": {"handlers": ["console"], "level": "DEBUG", "propagate": False},
    },
})
from fastapi import FastAPI,File,UploadFile,HTTPException,Request
from fastapi.responses import FileResponse,JSONResponse
from fastapi.staticfiles import StaticFiles
from harness import read_json,file_hash
from pydantic import BaseModel,Field
from starlette.middleware.trustedhost import TrustedHostMiddleware
from .db import ROOT,Store,Conflict,Missing,uid
from .processing import configuration
from .policy import approval_blockers
from .document_content import native_for,document_page,image_file
from .deletion import delete,cleanup,pending
from .metadata import extract as extract_metadata,FIELDS
from .source_tables import source_tables
from .agent_service import default_analysis,execute as run_agent,latest as latest_agent
from .agent_settings import settings
from .agent_diagnostics import health as agent_health

MAX_UPLOAD=100*1024*1024

class SessionInput(BaseModel):
    name:str|None=Field(default=None,max_length=128)
    # Backward-compatible optional session hints, never used as verified document metadata.
    entity:str|None=Field(default=None,max_length=128)
    supplier:str|None=Field(default=None,max_length=128)
    currency:str|None=Field(default=None,pattern=r"^[A-Z]{3}$")
    period_start:date|None=None
    period_end:date|None=None

class MetadataInput(BaseModel):
    revision_hash:str=Field(pattern=r"^[a-f0-9]{64}$")
    version:int=Field(ge=0)
    actor:str=Field(min_length=1,max_length=128)
    confirmed:bool
    supplier:str|None=Field(default=None,max_length=180)
    customer:str|None=Field(default=None,max_length=180)
    currency:str|None=Field(default=None,pattern=r"^[A-Z]{3}$")
    document_date:date|None=None
    period_start:date|None=None
    period_end:date|None=None

class JobInput(BaseModel):
    document_id:str
    mode:Literal["rules","hybrid"]="rules"

class AgentInput(BaseModel):
    prompt:str=Field(min_length=1,max_length=1000)
    mode:Literal["fast","agent"]="agent"
    model:str|None=Field(default=None,max_length=100)

class DecisionInput(BaseModel):
    revision_hash:str=Field(pattern=r"^[a-f0-9]{64}$")
    decision:Literal["approve","reject"]
    actor:str=Field(min_length=1,max_length=128)
    reason:str=Field(min_length=1,max_length=2000)
    confirmed:bool=False

def create_app(root=None):
    store=Store(root or Path(os.environ.get("OCRIA_STORAGE",str(ROOT/"storage"))))
    app=FastAPI(title="OCRia Intelligence Studio",version="4.4.0")
    app.state.store=store
    app.add_middleware(TrustedHostMiddleware,allowed_hosts=["127.0.0.1","localhost"])

    @app.middleware("http")
    async def local_browser_guard(request:Request,call_next):
        # No cross-origin writes, even from a public web page targeting localhost.
        if request.url.path.endswith("/documents") and request.method=="POST":
            declared=request.headers.get("content-length")
            if declared is not None:
                try:
                    if int(declared)>MAX_UPLOAD+1024*1024:
                        return JSONResponse(status_code=413,content={"detail":"Request exceeds upload limit"})
                except ValueError:
                    return JSONResponse(status_code=400,content={"detail":"Invalid content length"})
        origin=request.headers.get("origin")
        host=request.headers.get("host")
        if origin and origin not in ("http://"+str(host),"https://"+str(host)):
            return JSONResponse(status_code=403,content={"detail":"Cross-origin access denied"})
        response=await call_next(request)
        response.headers["Cache-Control"]="no-store"
        response.headers["X-Content-Type-Options"]="nosniff"
        return response

    @app.exception_handler(Missing)
    async def missing(request,exc):
        return JSONResponse(status_code=404,content={"detail":str(exc)})

    @app.exception_handler(Conflict)
    async def conflict(request,exc):
        return JSONResponse(status_code=409,content={"detail":str(exc)})

    @app.get("/health")
    def health():
        return {"status":"ok","database":"sqlite","mode":"local","worker":"separate_process"}

    @app.get("/api/agent/health")
    def ollama_health():
        return agent_health()

    @app.post("/api/sessions",status_code=201)
    def session(body:SessionInput=SessionInput()):
        if body.period_start and body.period_end and body.period_end<body.period_start:
            raise HTTPException(422,"Invalid session")
        return store.create_session(body.model_dump(mode="json"))

    @app.get("/api/sessions")
    def sessions():
        return store.sessions()

    @app.delete("/api/sessions/{sid}")
    def delete_session(sid:str):
        return delete(store,"session",sid)

    @app.delete("/api/documents/{did}")
    def delete_document(did:str):
        return delete(store,"document",did)

    @app.get("/api/deletions")
    def pending_deletions():
        return pending(store)

    @app.post("/api/deletions/{ticket}/retry")
    def retry_deletion(ticket:str):
        return cleanup(store,ticket)

    @app.get("/api/sessions/{sid}/documents")
    def documents(sid:str):
        return store.documents(sid)

    @app.post("/api/sessions/{sid}/documents",status_code=201)
    def upload(sid:str,file:UploadFile=File(...)):
        store.session(sid)
        name=(file.filename or "").replace("\\","/").split("/")[-1]
        if not name.lower().endswith(".pdf") or len(name)>255:
            raise HTTPException(415,"PDF only")
        did=uid()
        folder=store.files/did
        folder.mkdir()
        path=folder/"original.pdf"
        keep=False
        try:
            digest=hashlib.sha256()
            size=0
            with path.open("xb") as target:
                while chunk:=file.file.read(1024*1024):
                    if size==0 and not chunk.startswith(b"%PDF-"):
                        raise HTTPException(415,"Invalid PDF signature")
                    size+=len(chunk)
                    if size>MAX_UPLOAD:
                        raise HTTPException(413,"PDF exceeds 100 MiB")
                    digest.update(chunk)
                    target.write(chunk)
            if not size:
                raise HTTPException(422,"Empty PDF")
            document,keep=store.register(sid,did,name,digest.hexdigest(),size)
            return {**document,"duplicate_upload":not keep}
        finally:
            if not keep:
                shutil.rmtree(folder,ignore_errors=True)
            file.file.close()

    @app.get("/api/documents/{did}/file")
    def original(did:str):
        p=store.original(did)
        if not p.is_file():
            raise Missing("Original not found")
        return FileResponse(p,media_type="application/pdf",filename="original.pdf",content_disposition_type="inline")

    @app.post("/api/jobs",status_code=202)
    def enqueue(body:JobInput):
        doc=store.document(body.document_id)
        return store.enqueue(doc["id"],configuration(store,doc["session_id"],body.mode,document_id=doc["id"]))

    @app.get("/api/jobs/{jid}")
    def job(jid:str):
        return store.job(jid)

    @app.post("/api/jobs/{jid}/retry",status_code=202)
    def retry(jid:str):
        return store.retry(jid)

    @app.get("/api/jobs/{jid}/events")
    def events(jid:str,after:int=0):
        return store.events(jid,max(0,after))

    @app.get("/api/jobs/{jid}/results")
    def results(jid:str):
        r=store.result(jid)
        return {**r,"approval_blockers":approval_blockers(r["canonical"]),"decision":store.decision(jid)}

    def metadata_base(jid):
        stored=store.metadata(jid)
        if stored is not None:
            if stored["candidates"].get("version",0)<2:
                result=store.result(jid)
                native,_=native_for(store,jid)
                stored["candidates"]=extract_metadata(native,result["canonical"])
            return stored
        # Legacy results are inspected without rerunning OCR or modifying the original revision.
        result=store.result(jid)
        native,folder=native_for(store,jid)
        return {"job_id":jid,"revision_hash":result["revision_hash"],"candidates":extract_metadata(native,result["canonical"]),
                "verified":{},"version":0,"verified_by":None,"updated_at":None}

    def metadata_view(jid):
        record=metadata_base(jid)
        automatic=default_analysis(store,jid)
        if automatic:
            improved=automatic["analysis"].get("improvements",{}).get("metadata")
            if improved:
                record["candidates"]=improved
        record["automatic_analysis_ready"]=automatic is not None
        return record

    @app.get("/api/jobs/{jid}/metadata")
    def metadata(jid:str):
        return metadata_view(jid)

    @app.put("/api/jobs/{jid}/metadata")
    def verify_metadata(jid:str,body:MetadataInput):
        if not body.confirmed or not body.actor.strip():
            raise HTTPException(422,"Explicit metadata verification and reviewer name required")
        if body.period_start and body.period_end and body.period_end<body.period_start:
            raise HTTPException(422,"Period end must not precede period start")
        values={k:(v.strip() if isinstance(v,str) else v) for k,v in body.model_dump(mode="json").items() if k in FIELDS and v is not None}
        values={k:v for k,v in values.items() if v}
        current=metadata_view(jid)
        return store.verify_metadata(jid,body.revision_hash,body.version,values,body.actor.strip(),current["candidates"])

    @app.get("/api/jobs/{jid}/agent-analysis")
    def agent_analysis(jid:str):
        return {"automatic":default_analysis(store,jid),"latest_prompt":latest_agent(store,jid,"prompt")}

    @app.post("/api/jobs/{jid}/agent-analysis",status_code=201)
    def agent_prompt(jid:str,body:AgentInput):
        if not body.prompt.strip():
            raise HTTPException(422,"Prompt required")
        if body.mode=="fast" and not body.prompt.lower().strip().startswith("find text:"):
            raise HTTPException(422,"Fast prompt mode supports Find text: followed by exact text. Use local agent for semantic prompts.")
        if body.model is not None and body.model not in settings()["allowed_models"]:
            raise HTTPException(422,"Model not in local allowlist")
        return run_agent(store,jid,body.prompt.strip(),body.mode,body.model)

    @app.get("/api/jobs/{jid}/extracted")
    def extracted_data(jid:str):
        """Structured financial extraction ordered as: envelope → header → line_items → footer."""
        result=store.result(jid)
        canonical=result["canonical"]
        meta=metadata_view(jid)
        candidates=meta.get("candidates",{}).get("fields",{})
        def best(field):
            vals=candidates.get(field,[])
            return vals[0]["value"] if vals else None
        doc_type=canonical.get("classification",{}).get("type","unknown")
        from .agent_improvement import REQUIRED as _REQUIRED
        required_fields=_REQUIRED.get(doc_type,_REQUIRED["unknown"])
        found_required=sum(1 for f in required_fields if candidates.get(f))
        field_confidence=round(found_required/len(required_fields),4) if required_fields else 0.0
        confidence_pct=f"{round(field_confidence*100)}%"

        # --- Envelope (always first) ---
        out={"document_type":doc_type,"extraction_status":"verified","confidence":confidence_pct}

        # --- Header: doc reference fields + parties + dates ---
        # Field order per doc type: reference number, parties, dates, then period
        _header_fields={
            "statement": ("supplier","customer","currency","document_date","period_start","period_end"),
            "invoice":   ("invoice_number","supplier","customer","currency","document_date","due_date","purchase_order_number","payment_terms"),
            "credit_note":("credit_note_number","supplier","customer","currency","document_date"),
            "purchase_order":("purchase_order_number","supplier","customer","currency","document_date","delivery_date","payment_terms"),
            "receipt":   ("receipt_number","supplier","currency","document_date","payment_method"),
            "unknown":   ("supplier","customer","currency","document_date"),
        }
        for f in _header_fields.get(doc_type,_header_fields["unknown"]):
            v=best(f)
            if v:
                out[f]=v

        # --- Line items (middle) ---
        line_items=[]
        for statement in canonical.get("statements",[]):
            for row in statement.get("rows",[]):
                rfields=row.get("fields",{})
                def fv(k,_rf=rfields):
                    return _rf.get(k,{}).get("text") if isinstance(_rf.get(k),dict) else None
                # Statement rows vs invoice rows have different column sets
                if doc_type=="statement":
                    item={k:v for k,v in {
                        "date":fv("date"),
                        "activity":fv("activity") or fv("type"),
                        "document_number":fv("document_number") or fv("reference"),
                        "your_reference":fv("your_reference"),
                        "due_date":fv("due_date"),
                        "amount":fv("invoice_amount") or fv("amount"),
                        "payment":fv("payment"),
                        "balance":fv("balance"),
                    }.items() if v}
                else:
                    item={k:v for k,v in {
                        "date":fv("date"),
                        "description":fv("description") or fv("item_description"),
                        "quantity":fv("quantity") or fv("qty"),
                        "unit_price":fv("unit_price") or fv("price"),
                        "amount":fv("amount") or fv("invoice_amount"),
                        "tax":fv("tax"),
                    }.items() if v}
                if item:
                    line_items.append(item)
        if line_items:
            out["line_items"]=line_items

        # --- Footer: totals and financial summary (always last) ---
        _footer_fields={
            "statement":    ("opening_balance","total_invoiced","total_paid","balance_due"),
            "invoice":      ("subtotal","tax_rate","tax","total"),
            "credit_note":  ("subtotal","tax","total","reason"),
            "purchase_order":("total",),
            "receipt":      ("tax","total"),
            "unknown":      (),
        }
        for f in _footer_fields.get(doc_type,()):
            v=best(f)
            if v:
                out[f]=v

        return out

    @app.get("/api/jobs/{jid}/source-tables")
    def original_tables(jid:str):
        native,_=native_for(store,jid)
        result=source_tables(native)
        automatic=default_analysis(store,jid)
        roles={t["table_id"]:t["role"] for t in (automatic or {}).get("analysis",{}).get("improvements",{}).get("table_roles",[])}
        for table in result["tables"]:
            table["suggested_role"]=roles.get(table["id"])
        result["reconstructed_tables"]=(automatic or {}).get("analysis",{}).get("improvements",{}).get("reconstructed_tables",[])
        result["automatic_analysis_ready"]=automatic is not None
        improvements=(automatic or {}).get("analysis",{}).get("improvements",{})
        result["table_regions"]=improvements.get("table_regions",[])
        result["spatial_diagnostics"]=improvements.get("spatial_diagnostics",[])
        return result

    @app.get("/api/jobs/{jid}/pages")
    def page_geometry(jid:str):
        result=store.result(jid)
        path=store.artifacts(jid,create=False)/"native.json"
        if not path.is_file() or file_hash(path)!=result["native_sha256"]:
            raise Conflict("Native artifact unavailable or identity changed")
        native=read_json(path)
        return {"coordinate_space":"top-left PDF points","pages":[{"page":p["page"],"width":p.get("width"),"height":p.get("height")} for p in native["pages"]]}

    @app.get("/api/jobs/{jid}/layout")
    def layout_view(jid:str):
        native,_=native_for(store,jid)
        from .layout_analysis import normalize_for_agent
        normalized=normalize_for_agent(native,apply_reading_order=True)
        return normalized

    @app.get("/api/jobs/{jid}/pages/{page_number}/content")
    def page_content(jid:str,page_number:int):
        native,folder=native_for(store,jid)
        response=document_page(native,folder,page_number)
        cfg=json.loads(store.job(jid)["config_json"])
        response["image_extraction_enabled"]=bool(cfg.get("extract_images"))
        response["profile"]=cfg.get("studio_profile","legacy")
        automatic=default_analysis(store,jid)
        improvements=(automatic or {}).get("analysis",{}).get("improvements",{})
        response["reconstructed_tables"]=[t for t in improvements.get("reconstructed_tables",[]) if t["page"]==page_number]
        response["logo_candidates"]=[{k:v for k,v in g.items() if k!="file"} for g in improvements.get("logo_candidates",[]) if g["page"]==page_number]
        response["automatic_analysis_ready"]=automatic is not None
        response["table_regions"]=[r for r in improvements.get("table_regions",[]) if r["page"]==page_number]
        return response

    @app.get("/api/jobs/{jid}/graphics/{graphic_id}")
    def graphic_candidate(jid:str,graphic_id:str):
        automatic=default_analysis(store,jid)
        graphics=(automatic or {}).get("analysis",{}).get("improvements",{}).get("logo_candidates",[])
        g=next((g for g in graphics if g.get("id")==graphic_id),None)
        if not g or not re.fullmatch(r"[a-f0-9]{20}",graphic_id):
            raise Missing("Graphic candidate not found")
        root=(store.artifacts(jid,create=False)/"spatial_images").resolve()
        path=(root/("graphic-"+graphic_id+".png")).resolve()
        if path.parent!=root or not path.is_file() or g.get("file")!=path.name:
            raise Missing("Graphic candidate unavailable")
        return FileResponse(path,media_type="image/png",headers={"X-Content-Type-Options":"nosniff"})

    @app.get("/api/jobs/{jid}/images/{index}")
    def extracted_image(jid:str,index:int):
        native,folder=native_for(store,jid)
        path,mime=image_file(folder,native.get("images") or [],index)
        return FileResponse(path,media_type=mime,headers={"X-Content-Type-Options":"nosniff"})

    @app.get("/api/jobs/{jid}/artifacts/{name}")
    def artifact(jid:str,name:Literal["native.json","intelligent.json","canonical.json","transactions.csv"]):
        store.result(jid)
        path=store.artifacts(jid,create=False)/name
        if not path.is_file():
            raise Missing("Artifact not found")
        return FileResponse(path,filename=name,media_type="text/csv" if name.endswith(".csv") else "application/json")

    @app.post("/api/jobs/{jid}/decision",status_code=202)
    def decision(jid:str,body:DecisionInput):
        if not body.actor.strip() or not body.reason.strip():
            raise HTTPException(422,"Actor and reason required")
        return store.decide(jid,body.model_dump())

    # Same-origin local React build. Mount after all API routes so they retain precedence.
    frontend=ROOT/"frontend"/"dist"
    if (frontend/"index.html").is_file():
        app.mount("/",StaticFiles(directory=frontend,html=True),name="studio")
    else:
        @app.get("/",include_in_schema=False)
        def frontend_missing():
            return {"status":"frontend_not_built","instructions":"cd frontend; npm install; npm run build; restart FastAPI"}
    return app

app=create_app()
