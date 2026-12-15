"""LangGraph orchestration only. Checkpoint state stores IDs, never PDFs or OCR payloads."""
import os
# Local-only; no hosted tracing. Set before importing graph dependencies.
os.environ["LANGSMITH_TRACING"]="false"
os.environ["LANGCHAIN_TRACING"]="false"
os.environ["LANGCHAIN_TRACING_V2"]="false"
os.environ["LANGGRAPH_STRICT_MSGPACK"]="true"
from typing import TypedDict
from langgraph.graph import StateGraph,START,END
from langgraph.types import Command,interrupt
from langgraph.checkpoint.sqlite import SqliteSaver
from .policy import approval_blockers


class State(TypedDict,total=False):
    job_id:str
    revision_hash:str
    outcome:str


def compile_graph(store,service,saver):
    def ocr(state):
        jid=state["job_id"]
        store.stage(jid,"ocr")
        service.ocr(jid)
        return {}

    def intelligence(state):
        jid=state["job_id"]
        store.stage(jid,"intelligence")
        revision=service.intelligence(jid)
        return {"revision_hash":revision}

    def review(state):
        # No irreversible side effects before interrupt; this node re-executes on resume.
        jid=state["job_id"]
        revision=state["revision_hash"]
        response=interrupt({"type":"document_review","job_id":jid,"revision_hash":revision})
        decision=store.decision(jid)
        if not decision or response!=decision["decision"] or decision["revision_hash"]!=revision:
            raise ValueError("Missing or stale persisted decision")
        if response=="approve":
            r=store.result(jid)
            if not decision["confirmed"] or approval_blockers(r["canonical"]):
                raise ValueError("Approval policy failed")
        return {"outcome":"approved" if response=="approve" else "rejected"}

    graph=StateGraph(State)
    graph.add_node("ocr",ocr)
    graph.add_node("intelligence",intelligence)
    graph.add_node("review",review)
    graph.add_edge(START,"ocr")
    graph.add_edge("ocr","intelligence")
    graph.add_edge("intelligence","review")
    graph.add_edge("review",END)
    return graph.compile(checkpointer=saver)


def interrupted(snapshot):
    return any(getattr(task,"interrupts",()) for task in snapshot.tasks)


def run_claimed(graph,store,job):
    """Exactly one worker owns a claimed job. Retry from durable checkpoints."""
    jid=job["id"]
    config={"configurable":{"thread_id":jid},"recursion_limit":16}
    try:
        snapshot=graph.get_state(config)
        if not snapshot.values:
            graph.invoke({"job_id":jid},config,durability="sync")
        elif snapshot.values.get("job_id")!=jid:
            raise ValueError("Checkpoint identity mismatch")
        elif interrupted(snapshot):
            decision=store.decision(jid)
            if decision:
                graph.invoke(Command(resume=decision["decision"]),config,durability="sync")
        elif snapshot.next:
            graph.invoke(None,config,durability="sync")
        snapshot=graph.get_state(config)
        if interrupted(snapshot):
            store.finish(jid,"awaiting_review")
        elif not snapshot.next and snapshot.values.get("outcome") in ("approved","rejected"):
            store.finish(jid,snapshot.values["outcome"])
        else:
            raise RuntimeError("Graph stopped without a terminal result or review interrupt")
    except Exception as exc:
        # No document content or local paths in database error messages.
        store.finish(jid,"failed",type(exc).__name__)
    return store.job(jid)
