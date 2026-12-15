"""Local single-user persistence. Financial values remain JSON decimal strings."""
import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]

def now():
    return datetime.now(timezone.utc).isoformat()

def uid():
    return uuid.uuid4().hex

def dump(obj):
    return json.dumps(obj,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False)

class Conflict(Exception):
    pass

class Missing(Exception):
    pass

class Store:
    def __init__(self,root):
        self.root=Path(root).resolve()
        self.root.mkdir(parents=True,exist_ok=True)
        self.path=self.root/"studio.sqlite3"
        self.checkpoints=self.root/"checkpoints.sqlite3"
        self.memory=self.root/"templates.sqlite3"
        self.files=self.root/"documents"
        self.files.mkdir(exist_ok=True)
        with self.connection() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript("""
                CREATE TABLE IF NOT EXISTS sessions(
                    id TEXT PRIMARY KEY, entity TEXT NOT NULL, supplier TEXT NOT NULL,
                    currency TEXT NOT NULL, period_start TEXT NOT NULL, period_end TEXT NOT NULL,
                    created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS documents(
                    id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id),
                    name TEXT NOT NULL, sha256 TEXT NOT NULL, size INTEGER NOT NULL,
                    created_at TEXT NOT NULL, UNIQUE(session_id,sha256));
                CREATE TABLE IF NOT EXISTS jobs(
                    id TEXT PRIMARY KEY, document_id TEXT NOT NULL UNIQUE REFERENCES documents(id),
                    status TEXT NOT NULL, stage TEXT NOT NULL, config_json TEXT NOT NULL,
                    error_code TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status,created_at);
                CREATE TABLE IF NOT EXISTS results(
                    job_id TEXT PRIMARY KEY REFERENCES jobs(id), revision_hash TEXT NOT NULL,
                    native_sha256 TEXT NOT NULL, canonical_json TEXT NOT NULL, metrics_json TEXT NOT NULL,
                    created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS decisions(
                    job_id TEXT PRIMARY KEY REFERENCES jobs(id), revision_hash TEXT NOT NULL,
                    decision TEXT NOT NULL CHECK(decision IN ('approve','reject')),
                    actor TEXT NOT NULL, reason TEXT NOT NULL, confirmed INTEGER NOT NULL,
                    created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS events(
                    id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT REFERENCES jobs(id),
                    event TEXT NOT NULL, detail_json TEXT NOT NULL, created_at TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS idx_events_job ON events(job_id,id);
                CREATE TABLE IF NOT EXISTS pending_deletions(
                    id TEXT PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('session','document')),
                    payload_json TEXT NOT NULL, created_at TEXT NOT NULL, error_code TEXT);
            """)

    @contextmanager
    def connection(self):
        c=sqlite3.connect(self.path,timeout=10)
        c.row_factory=sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("PRAGMA busy_timeout=10000")
        try:
            with c:
                yield c
        finally:
            c.close()

    def event(self,c,job_id,event,detail=None):
        c.execute("INSERT INTO events(job_id,event,detail_json,created_at) VALUES(?,?,?,?)",
                  (job_id,event,dump(detail or {}),now()))

    @staticmethod
    def one(c,sql,args=()):
        row=c.execute(sql,args).fetchone()
        if row is None:
            raise Missing("Record not found")
        return dict(row)

    def session(self,sid):
        with self.connection() as c:
            return self.one(c,"SELECT * FROM sessions WHERE id=?",(sid,))

    def create_session(self,data):
        sid=uid()
        with self.connection() as c:
            c.execute("INSERT INTO sessions VALUES(?,?,?,?,?,?,?)",
                      (sid,data["entity"],data["supplier"],data["currency"],data["period_start"],data["period_end"],now()))
        return self.session(sid)

    def sessions(self):
        with self.connection() as c:
            return [dict(r) for r in c.execute("SELECT * FROM sessions ORDER BY created_at DESC")]

    def document(self,did):
        with self.connection() as c:
            return self.one(c,"SELECT * FROM documents WHERE id=?",(did,))

    def documents(self,sid):
        self.session(sid)
        with self.connection() as c:
            return [dict(r) for r in c.execute("""SELECT d.*,j.id job_id,j.status job_status
                FROM documents d LEFT JOIN jobs j ON j.document_id=d.id
                WHERE session_id=? ORDER BY d.created_at""",(sid,))]

    def register(self,sid,did,name,digest,size):
        # Caller has finished writing a UUID-addressed original file.
        with self.connection() as c:
            c.execute("BEGIN IMMEDIATE")
            self.one(c,"SELECT id FROM sessions WHERE id=?",(sid,))
            existing=c.execute("SELECT * FROM documents WHERE session_id=? AND sha256=?",(sid,digest)).fetchone()
            if existing:
                return dict(existing),False
            c.execute("INSERT INTO documents VALUES(?,?,?,?,?,?)",(did,sid,name,digest,size,now()))
            return self.one(c,"SELECT * FROM documents WHERE id=?",(did,)),True

    def original(self,did):
        self.document(did)
        return self.files/did/"original.pdf"

    def artifacts(self,job_id,create=True):
        self.job(job_id)
        path=self.root/"artifacts"/job_id
        if create:
            path.mkdir(parents=True,exist_ok=True)
        return path

    def enqueue(self,did,cfg):
        with self.connection() as c:
            c.execute("BEGIN IMMEDIATE")
            self.one(c,"SELECT id FROM documents WHERE id=?",(did,))
            existing=c.execute("SELECT * FROM jobs WHERE document_id=?",(did,)).fetchone()
            if existing:
                return dict(existing)
            jid=uid()
            stamp=now()
            c.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?)",
                      (jid,did,"queued","queued",dump(cfg),None,stamp,stamp))
            self.event(c,jid,"queued")
            return self.one(c,"SELECT * FROM jobs WHERE id=?",(jid,))

    def job(self,jid):
        with self.connection() as c:
            return self.one(c,"SELECT * FROM jobs WHERE id=?",(jid,))

    def claim(self):
        with self.connection() as c:
            c.execute("BEGIN IMMEDIATE")
            row=c.execute("SELECT id FROM jobs WHERE status='queued' ORDER BY created_at,id LIMIT 1").fetchone()
            if row is None:
                return None
            jid=row["id"]
            c.execute("UPDATE jobs SET status='running',error_code=NULL,updated_at=? WHERE id=?",(now(),jid))
            self.event(c,jid,"claimed")
            return self.one(c,"SELECT * FROM jobs WHERE id=?",(jid,))

    def stage(self,jid,stage):
        with self.connection() as c:
            c.execute("UPDATE jobs SET stage=?,updated_at=? WHERE id=? AND status='running'",(stage,now(),jid))
            self.event(c,jid,"stage",{"stage":stage})

    def finish(self,jid,status,error=None):
        if status not in ("awaiting_review","approved","rejected","failed"):
            raise ValueError("Invalid terminal or waiting state")
        with self.connection() as c:
            changed=c.execute("UPDATE jobs SET status=?,stage=?,error_code=?,updated_at=? WHERE id=? AND status='running'",
                              (status,status,error,now(),jid)).rowcount
            if changed!=1:
                raise Conflict("Job is not running")
            self.event(c,jid,status,{"error_code":error} if error else {})
            return self.one(c,"SELECT * FROM jobs WHERE id=?",(jid,))

    def retry(self,jid):
        with self.connection() as c:
            c.execute("BEGIN IMMEDIATE")
            if c.execute("UPDATE jobs SET status='queued',error_code=NULL,updated_at=? WHERE id=? AND status='failed'",
                         (now(),jid)).rowcount!=1:
                raise Conflict("Only failed jobs can be retried")
            self.event(c,jid,"retry")
        return self.job(jid)

    def recover_stopped_worker(self):
        """Call only after ALL worker processes have stopped."""
        with self.connection() as c:
            c.execute("BEGIN IMMEDIATE")
            ids=[r["id"] for r in c.execute("SELECT id FROM jobs WHERE status='running'")]
            for jid in ids:
                c.execute("UPDATE jobs SET status='queued',updated_at=? WHERE id=?",(now(),jid))
                self.event(c,jid,"operator_recovery")
            return len(ids)

    def save_result(self,jid,revision,native_hash,canonical,metrics):
        with self.connection() as c:
            c.execute("INSERT OR IGNORE INTO results VALUES(?,?,?,?,?,?)",
                      (jid,revision,native_hash,dump(canonical),dump(metrics),now()))
            stored=self.one(c,"SELECT revision_hash,native_sha256 FROM results WHERE job_id=?",(jid,))
            if stored!={"revision_hash":revision,"native_sha256":native_hash}:
                raise Conflict("Immutable result differs from prior revision")

    def result(self,jid):
        with self.connection() as c:
            r=self.one(c,"SELECT * FROM results WHERE job_id=?",(jid,))
        r["canonical"]=json.loads(r.pop("canonical_json"))
        r["metrics"]=json.loads(r.pop("metrics_json"))
        return r

    def decision(self,jid):
        with self.connection() as c:
            row=c.execute("SELECT * FROM decisions WHERE job_id=?",(jid,)).fetchone()
            return dict(row) if row else None

    def decide(self,jid,data):
        from .policy import approval_blockers
        with self.connection() as c:
            c.execute("BEGIN IMMEDIATE")
            job=self.one(c,"SELECT * FROM jobs WHERE id=?",(jid,))
            r=self.one(c,"SELECT * FROM results WHERE job_id=?",(jid,))
            if r["revision_hash"]!=data["revision_hash"]:
                raise Conflict("Stale result revision")
            if job["status"]!="awaiting_review":
                raise Conflict("Job is not waiting for review")
            canonical=json.loads(r["canonical_json"])
            if data["decision"]=="approve":
                blockers=approval_blockers(canonical)
                if blockers:
                    raise Conflict("Approval blocked: "+", ".join(blockers))
                if not data["confirmed"]:
                    raise Conflict("Explicit source review confirmation required")
            c.execute("INSERT INTO decisions VALUES(?,?,?,?,?,?,?)",
                      (jid,r["revision_hash"],data["decision"],data["actor"],data["reason"],int(data["confirmed"]),now()))
            self.event(c,jid,"review_decision",{"decision":data["decision"],"revision_hash":r["revision_hash"]})
            c.execute("UPDATE jobs SET status='queued',stage='resume_review',updated_at=? WHERE id=?",(now(),jid))
        return self.job(jid)

    def events(self,jid,after=0):
        self.job(jid)
        with self.connection() as c:
            result=[]
            for row in c.execute("SELECT id,job_id,event,detail_json,created_at FROM events WHERE job_id=? AND id>? ORDER BY id LIMIT 1000",(jid,after)):
                item=dict(row)
                item["detail"]=json.loads(item.pop("detail_json"))
                result.append(item)
            return result
