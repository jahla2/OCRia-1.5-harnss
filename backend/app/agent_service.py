"""Persist analysis runs in Studio SQLite, independent of financial revisions."""
import hashlib
import json
from .db import dump,now,uid,Conflict
from .document_content import native_for
from .metadata import extract
from .source_tables import source_tables
from .agent_core import VERSION
from .agent_graph import run
from .agent_improvement import enrich,suggestions,table_roles

def record(row):
    if not row:
        return None
    data=dict(row)
    data["analysis"]=json.loads(data.pop("output_json"))
    return data

def latest(store,jid,kind):
    result=store.result(jid)
    with store.connection() as c:
        row=c.execute("""SELECT * FROM agent_runs WHERE job_id=? AND kind=? AND version=?
            AND revision_hash=? AND native_sha256=? ORDER BY created_at DESC,id DESC LIMIT 1""",
            (jid,kind,VERSION,result["revision_hash"],result["native_sha256"])).fetchone()
    return record(row)

def execute(store,jid,prompt="",mode="fast",model="qwen3.5:0.8b",kind="prompt",native=None,result=None):
    result=result or store.result(jid)
    if kind=="automatic":
        cached=latest(store,jid,kind)
        if cached:
            return cached
    if native is None:
        native,_=native_for(store,jid)
    metadata=enrich(native,extract(native,result["canonical"]))
    analysis=run(native,source_tables(native),metadata,prompt,"automatic" if kind=="automatic" else mode,model)
    if kind=="automatic":
        enhanced,added=suggestions(metadata,analysis)
        analysis["improvements"]={"metadata":enhanced,"added_model_candidates":added,"table_roles":table_roles(analysis)}
    rid=hashlib.sha256(f"{jid}:{result['native_sha256']}:{VERSION}:auto".encode()).hexdigest() if kind=="automatic" else uid()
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
    with store.connection() as c:
        rows=c.execute("""SELECT j.id FROM jobs j JOIN results r ON r.job_id=j.id
            WHERE j.status IN ('awaiting_review','approved','rejected')
            AND NOT EXISTS(SELECT 1 FROM agent_runs a WHERE a.job_id=j.id AND a.kind='automatic'
            AND a.version=? AND a.revision_hash=r.revision_hash AND a.native_sha256=r.native_sha256)
            ORDER BY j.created_at,j.id""",(VERSION,))
        return next((row["id"] for row in rows if row["id"] not in exclude),None)

