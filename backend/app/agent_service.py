"""Persist analysis runs in Studio SQLite, independent of financial revisions."""
import hashlib
import json
import time
from datetime import datetime,timezone
from .db import dump,now,uid,Conflict
from .document_content import native_for
from .metadata import extract
from .source_tables import source_tables
from .agent_core import VERSION
from .agent_graph import run
from .agent_improvement import enrich,suggestions,table_roles
from .agent_settings import settings
from .visual_evidence import analyze_spatial
from harness import file_hash

def record(row):
    if not row:
        return None
    data=dict(row)
    data["analysis"]=json.loads(data.pop("output_json"))
    return data

def config_signature(cfg):
    return hashlib.sha256(dump(cfg).encode()).hexdigest()


def latest(store,jid,kind,cfg=None):
    result=store.result(jid)
    condition=" AND json_extract(output_json,'$.config_signature')=?" if kind=="automatic" else ""
    args=(jid,kind,VERSION,result["revision_hash"],result["native_sha256"])
    if kind=="automatic":
        try:
            args+=(config_signature(cfg or settings()),)
        except (ValueError,OSError):
            return None
    with store.connection() as c:
        row=c.execute("""SELECT * FROM agent_runs WHERE job_id=? AND kind=? AND version=?
            AND revision_hash=? AND native_sha256=?"""+condition+" ORDER BY created_at DESC,id DESC LIMIT 1",args).fetchone()
    return record(row)

RETRYABLE={"unavailable","timeout","model_busy"}


def retry_due(cached):
    if not cached:
        return False
    a=cached["analysis"]
    if a.get("model_status") not in RETRYABLE or a.get("retry_attempt",0)>=1:
        return False
    try:
        created=datetime.fromisoformat(cached["created_at"])
        return (datetime.now(timezone.utc)-created).total_seconds()>=60
    except (ValueError,TypeError):
        return False


def execute(store,jid,prompt="",mode="fast",model=None,kind="prompt",native=None,result=None):
    result=result or store.result(jid)
    cfg=settings()
    cached=None
    if kind=="automatic":
        cached=latest(store,jid,kind,cfg)
        if cached and not retry_due(cached):
            return cached
    if native is None:
        native,_=native_for(store,jid)
    metadata=enrich(native,extract(native,result["canonical"]))
    spatial=None
    started=time.monotonic()
    if kind=="automatic":
        # Digital-PDF reinspection is allowed only against the registered source.
        doc=store.document(store.job(jid)["document_id"])
        original=store.original(doc["id"])
        valid=original.is_file() and file_hash(original)==doc["sha256"]
        spatial=analyze_spatial(native,original if valid else None,store.artifacts(jid))
        if not valid:
            spatial["diagnostics"].append({"stage":"source_identity","status":"unavailable_or_changed"})
        if valid:
            spatial["pdf_path"]=str(original)
        spatial["elapsed_ms"]=round((time.monotonic()-started)*1000,3)
    analysis=run(native,source_tables(native),metadata,prompt,"automatic" if kind=="automatic" else mode,model,spatial=spatial,config=cfg)
    analysis["config_signature"]=config_signature(cfg)
    analysis["retry_attempt"]=1 if cached else 0
    if kind=="automatic":
        enhanced,added=suggestions(metadata,analysis)
        analysis["improvements"]={"metadata":enhanced,"added_model_candidates":added,"table_roles":table_roles(analysis),
                                  "reconstructed_tables":spatial["tables"],"logo_candidates":spatial["logo_candidates"],
                                  "spatial_diagnostics":spatial["diagnostics"],"table_regions":spatial.get("regions",[]),"spatial_elapsed_ms":spatial["elapsed_ms"]}
    rid=hashlib.sha256(f"{jid}:{result['native_sha256']}:{result['revision_hash']}:{VERSION}:{analysis['config_signature']}:{analysis['retry_attempt']}:auto".encode()).hexdigest() if kind=="automatic" else uid()
    with store.connection() as c:
        c.execute("BEGIN IMMEDIATE")
        current=store.one(c,"SELECT revision_hash,native_sha256 FROM results WHERE job_id=?",(jid,))
        if current["revision_hash"]!=result["revision_hash"] or current["native_sha256"]!=result["native_sha256"]:
            raise Conflict("Source revision changed")
        c.execute("""INSERT OR IGNORE INTO agent_runs(id,job_id,kind,version,revision_hash,native_sha256,prompt,output_json,created_at)
            VALUES(?,?,?,?,?,?,?,?,?)""",(rid,jid,kind,VERSION,result["revision_hash"],result["native_sha256"],prompt,dump(analysis),now()))
        return record(store.one(c,"SELECT * FROM agent_runs WHERE id=?",(rid,)))

def default_analysis(store,jid):
    # Read only. GET requests never trigger inference.
    return latest(store,jid,"automatic")

def pending_automatic(store,exclude=()):
    try:
        signature=config_signature(settings())
    except (ValueError,OSError):
        # Invalid model config must not stop the OCR worker.
        return None
    with store.connection() as c:
        rows=c.execute("""SELECT j.id FROM jobs j JOIN results r ON r.job_id=j.id
            LEFT JOIN agent_runs a ON a.id=(SELECT run.id FROM agent_runs run WHERE run.job_id=j.id
                AND run.kind='automatic' AND run.version=? AND run.revision_hash=r.revision_hash
                AND run.native_sha256=r.native_sha256 AND json_extract(run.output_json,'$.config_signature')=?
                ORDER BY run.created_at DESC,run.id DESC LIMIT 1)
            WHERE j.status IN ('awaiting_review','approved','rejected') AND
            (a.id IS NULL OR (json_extract(a.output_json,'$.model_status') IN ('unavailable','timeout','model_busy')
                AND COALESCE(json_extract(a.output_json,'$.retry_attempt'),0)<1
                AND datetime(a.created_at)<=datetime('now','-60 seconds')))
            ORDER BY (a.id IS NOT NULL),j.created_at,j.id""",(VERSION,signature))
        return next((row["id"] for row in rows if row["id"] not in exclude),None)

