"""LangGraph orchestration only. Checkpoint state stores IDs, never PDFs or OCR payloads."""
import os
# Local-only; no hosted tracing. Set before importing graph dependencies.
os.environ["LANGSMITH_TRACING"]="false"
os.environ["LANGCHAIN_TRACING"]="false"
os.environ["LANGCHAIN_TRACING_V2"]="false"
os.environ["LANGGRAPH_STRICT_MSGPACK"]="true"
from typing import TypedDict
from langgraph.graph import StateGraph,START,END
from langgraph.checkpoint.sqlite import SqliteSaver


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
        return {"revision_hash":revision,"outcome":"approved"}

    graph=StateGraph(State)
    graph.add_node("ocr",ocr)
    graph.add_node("intelligence",intelligence)
    graph.add_edge(START,"ocr")
    graph.add_edge("ocr","intelligence")
    graph.add_edge("intelligence",END)
    return graph.compile(checkpointer=saver)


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
        elif snapshot.next:
            graph.invoke(None,config,durability="sync")
        snapshot=graph.get_state(config)
        if not snapshot.next and snapshot.values.get("outcome") in ("approved","rejected"):
            outcome=snapshot.values["outcome"]
            current=store.job(jid)
            if current["status"]==outcome:
                # Already finished (e.g. crash after finish but before ack) — idempotent
                return current
            return store.finish(jid,outcome)
        else:
            raise RuntimeError("Graph stopped without a terminal outcome")
    except Exception as exc:
        # No document content or local paths in database error messages.
        return store.finish(jid,"failed",type(exc).__name__)
