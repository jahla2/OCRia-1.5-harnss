"""Persist analysis runs in Studio SQLite, independent of financial revisions."""
import hashlib
import json
from .db import dump,now,uid,Conflict
from .document_content import native_for
from .metadata import extract
from .source_tables import source_tables
from .agent_core import VERSION
from .agent_graph import run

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
    analysis=run(native,source_tables(native),extract(native,result["canonical"]),prompt,mode,model)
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
    return execute(store,jid,kind="automatic")
