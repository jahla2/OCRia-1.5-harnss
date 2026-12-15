"""Durable, scoped deletion of Studio-owned data.

The application transaction removes registry rows and records a cleanup journal
before touching other databases or files. Cleanup is idempotent and retryable.
Never remove input files outside Studio storage or shared database files.
"""
import json
import re
import shutil
import sqlite3
from contextlib import closing
from .db import Conflict, Missing, dump, now, uid


def checked_id(value):
    if not isinstance(value,str) or not re.fullmatch(r"[a-f0-9]{32}",value):
        raise Conflict("Invalid storage identifier")
    return value


def remove_folder(store,category,identifier):
    checked_id(identifier)
    if category not in ("documents","artifacts"):
        raise ValueError("Invalid storage category")
    base=store.root/category
    target=base/identifier
    # Refuse symlinks/junctions at either root, including dangling links.
    if base.is_symlink() or base.is_junction() or target.is_symlink() or target.is_junction():
        raise Conflict("Storage folder is a link; manual inspection required")
    if base.resolve()!=base or target.resolve().parent!=base:
        raise Conflict("Storage folder escaped its root")
    if target.exists():
        if not target.is_dir():
            raise Conflict("Expected storage folder is not a directory")
        shutil.rmtree(target)
    if target.exists():
        raise OSError("Storage folder remains after deletion")


def prepare(store,kind,identifier):
    checked_id(identifier)
    with store.connection() as c:
        c.execute("BEGIN IMMEDIATE")
        if kind=="session":
            store.one(c,"SELECT id FROM sessions WHERE id=?",(identifier,))
            scope=identifier
            documents=[r["id"] for r in c.execute("SELECT id FROM documents WHERE session_id=?",(identifier,))]
        elif kind=="document":
            scope=store.one(c,"SELECT session_id FROM documents WHERE id=?",(identifier,))["session_id"]
            documents=[identifier]
        else:
            raise ValueError("Unsupported deletion kind")
        jobs=[]
        for did in documents:
            checked_id(did)
            job=c.execute("SELECT id,status FROM jobs WHERE document_id=?",(did,)).fetchone()
            if job:
                if job["status"] in ("queued","running"):
                    raise Conflict("Cannot delete while a job is queued or running. Wait for it to finish processing.")
                jobs.append(checked_id(job["id"]))
        # Absorb any older failed document cleanup from this same session.
        # A successful session deletion must not leave one of its former files behind.
        if kind=="session":
            for entry in c.execute("SELECT id,payload_json FROM pending_deletions WHERE kind='document'").fetchall():
                previous=json.loads(entry["payload_json"])
                if previous.get("session_id")==scope:
                    documents.extend(checked_id(v) for v in previous["document_ids"])
                    jobs.extend(checked_id(v) for v in previous["job_ids"])
                    c.execute("DELETE FROM pending_deletions WHERE id=?",(entry["id"],))
        documents=list(dict.fromkeys(documents))
        jobs=list(dict.fromkeys(jobs))
        ticket=uid()
        payload={"document_ids":documents,"job_ids":jobs,"session_id":scope}
        c.execute("INSERT INTO pending_deletions(id,kind,payload_json,created_at) VALUES(?,?,?,?)",
                  (ticket,kind,dump(payload),now()))
        # Explicit child-first removal supports existing databases without FK cascades.
        for jid in jobs:
            for table in ("events","decisions","document_metadata","agent_runs","results"):
                c.execute(f"DELETE FROM {table} WHERE job_id=?",(jid,))
            c.execute("DELETE FROM jobs WHERE id=?",(jid,))
        for did in documents:
            c.execute("DELETE FROM documents WHERE id=?",(did,))
        if kind=="session":
            c.execute("DELETE FROM sessions WHERE id=?",(identifier,))
    return ticket


def cleanup(store,ticket):
    checked_id(ticket)
    # Serialize retries; the worker's claim transaction cannot race deletion.
    # No target job exists by this point, and API read paths never create folders.
    with store.connection() as c:
        c.execute("BEGIN IMMEDIATE")
        entry=c.execute("SELECT * FROM pending_deletions WHERE id=?",(ticket,)).fetchone()
        if entry is None:
            return {"status":"deleted","cleanup_id":ticket,"already_completed":True}
        payload=json.loads(entry["payload_json"])
        try:
            for did in payload["document_ids"]:
                remove_folder(store,"documents",did)
            for jid in payload["job_ids"]:
                remove_folder(store,"artifacts",jid)
            if payload["job_ids"] and store.checkpoints.exists():
                from langgraph.checkpoint.sqlite import SqliteSaver
                with SqliteSaver.from_conn_string(str(store.checkpoints)) as saver:
                    for jid in payload["job_ids"]:
                        saver.delete_thread(jid)
            # New memory is per-document; legacy session memory is removed only with its session.
            sid=payload["session_id"]
            scopes=list(payload["document_ids"])
            if entry["kind"]=="session" and sid:
                scopes.append(sid)
            if scopes and store.memory.exists():
                with closing(sqlite3.connect(store.memory,timeout=5)) as memory, memory:
                    tables={r[0] for r in memory.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                    for table in ("approved_layouts","approved_schemas"):
                        if table in tables:
                            memory.executemany(f"DELETE FROM {table} WHERE scope=?",[(scope,) for scope in scopes])
        except Exception as exc:
            c.execute("UPDATE pending_deletions SET error_code=? WHERE id=?",(type(exc).__name__,ticket))
            return {"status":"cleanup_pending","cleanup_id":ticket,"error_code":type(exc).__name__,
                    "documents_deleted":len(payload["document_ids"]),"jobs_deleted":len(payload["job_ids"])}
        c.execute("DELETE FROM pending_deletions WHERE id=?",(ticket,))
        return {"status":"deleted","cleanup_id":ticket,"documents_deleted":len(payload["document_ids"]),
                "jobs_deleted":len(payload["job_ids"])}


def delete(store,kind,identifier):
    return cleanup(store,prepare(store,kind,identifier))


def pending(store):
    with store.connection() as c:
        return [dict(r) for r in c.execute("SELECT id,kind,created_at,error_code FROM pending_deletions ORDER BY created_at")]
