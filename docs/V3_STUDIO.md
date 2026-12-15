# OCRia Studio V3.0 foundation (LangGraph + SQLite)

## Design decisions
Keep the existing V2.1 harness and intelligence code unchanged. LangGraph is workflow orchestration, not a replacement OCR/LLM. Nodes call existing deterministic Python services. The document graph parses a PDF, analyzes it, persists canonical evidence, then interrupts for an explicit human decision. It uses synchronous durable checkpointing and a stable job ID as thread_id. The local worker is separate from the FastAPI process; a pending review does not keep CPU inference running.

Three SQLite files are created locally in storage/:
- studio.sqlite3: sessions, documents, jobs, immutable canonical result revisions/metrics, approval decisions, audit events.
- checkpoints.sqlite3: LangGraph graph state and pending interrupts.
- templates.sqlite3: existing scoped V2.1 template memory (created when the engine runs).
Original PDFs/native.json/intelligent.json/canonical.json/CSV are stored under UUID-based paths in storage/, not embedded in graph state. Canonical result JSON is also stored in SQLite. SQLite and filesystem data are ignored by Git. No external inference or hosted tracing is configured. Rules is default; explicit hybrid uses the existing local Ollama fallback only.

## Install and run on Windows (repository root)
    .\.venv\Scripts\Activate.ps1
    python -m pip install -r requirements-studio.txt
    python -m unittest discover -s tests -v
    python -m unittest discover -s backend/tests -v

Terminal 1 (loopback only; do not expose to LAN/public internet):
    python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000

Terminal 2 (same repo, same virtual environment):
    python -m backend.app.worker

Visit http://127.0.0.1:8000/docs (default Swagger UI assets may require network; the local REST API and /openapi.json do not). Register a session, upload a PDF, queue a job, inspect job status and results. The worker pauses at awaiting_review. All documents require explicit review even when financial checks pass.

PowerShell 5.1 example:
    $api = "http://127.0.0.1:8000"
    $session = Invoke-RestMethod "$api/api/sessions" -Method Post -ContentType "application/json" -Body (@{
      entity="Test entity"; supplier="Electric Laundry"; currency="NZD"
      period_start="2024-02-01"; period_end="2024-02-29"
    } | ConvertTo-Json)
    $file = "E:\RECS_Data\test 3\Electric Laundry\Electric Laundry Repair 1.pdf"
    $doc = curl.exe -sS -f -F "file=@$file" "$api/api/sessions/$($session.id)/documents" | ConvertFrom-Json
    $job = Invoke-RestMethod "$api/api/jobs" -Method Post -ContentType "application/json" -Body (@{
      document_id=$doc.id; mode="rules"
    } | ConvertTo-Json)
    Invoke-RestMethod "$api/api/jobs/$($job.id)"
    # After status is awaiting_review:
    $result = Invoke-RestMethod "$api/api/jobs/$($job.id)/results"
    $result.metrics
    $result.approval_blockers
    $result.canonical.statements.validation

Use Swagger to submit a decision after checking the actual PDF and all required fields. Provide revision_hash, approve/reject, actor, reason and confirmed=true for approval. This attests human review; it does not manufacture geometry or edit source fields. Hard structural/financial issues block approval. Review correction endpoints are next milestone. The MVP does not allow a reviewer to alter immutable results yet.

## Job lifecycle and recovery
queued -> running -> awaiting_review -> queued -> running -> approved/rejected.
An exception becomes failed; POST /api/jobs/{id}/retry retries using the same checkpoint. Uploading the identical PDF into the same session returns the same document. Enqueue is idempotent per document; changing mode requires a new document/session in this foundation. An exclusive OS-held worker lock prevents concurrent worker processes for the same storage directory. On worker restart, after acquiring that lock, stranded running jobs are automatically requeued. The first local MVP uses a single worker, no cancellation, and polling event endpoints rather than SSE. Failed graph steps resume from checkpoints where possible; immutable result insertion and source/native SHA-256 checks guard replay. A crash before the OCR completion marker may repeat OCR.

## Scope and next stages
This is M1 foundation only. No Angular UI, field editing, consolidation, ERP imports, reconciliation, production authentication, multi-tenant authorization, or automatic ERP posting yet. Session metadata is user supplied, not verified supplier identity. The upload checks PDF signature/size; the worker uses pypdf to reject encrypted PDFs and independently count source pages, then requires the OCR page sequence/count to match. Verify malformed inputs, resource limits and real encrypted/corrupt fixtures before production. Local storage is not encrypted by this code. Actor names are local attestations, not authenticated identities. Do not expose the API beyond loopback. Original file and SQLite paths must be trusted local storage; use backup/retention policy before production.

M2: canonical transaction contract, field revisions and review UI. M3: consolidation of approved snapshots, duplicate decisions and ERP CSV mapping. M4: deterministic exact/tolerance reconciliation with explicit exception decisions. Keep those domains independent from LangGraph and store versioned outputs in SQLite. A session-level graph can then orchestrate approved documents and ERP inputs. No financial values or match decisions are delegated to a generative model.

Official reference:
- https://docs.langchain.com/oss/python/langgraph/interrupts
- https://docs.langchain.com/oss/python/langgraph/persistence
- https://pypi.org/project/langgraph-checkpoint-sqlite/

Test status: added synthetic API/checkpoint tests; local execution and latency verification are required. Dependencies are selected for Python 3.12 and must be installed/verified in the user's environment.


Update: [V3.1 React UI](V3.1_REACT.md) now supplies the review frontend (read-only extracted fields plus approval/rejection). React replaces the earlier proposed Angular frontend. Other limitations still apply.
