# V4.1 — Evidence-grounded local document agent

## Implemented scope
Additive V4.0/V4.1 foundation and partial V4.2/V4.3. Native OCR and source-table UI are unchanged. A document-scoped evidence index includes original text items, lines, layout blocks in native order, image metadata and native/source-geometry table cells with source references. Built-in schema field lists and rule candidates are advisory, not a general schema registry. Outstanding-invoice validation is a separate advisory calculation on eligible complete source tables; it does not change V2.1 validation or approval blockers. No arbitrary model prose or invented values are accepted: select_evidence requires an exposed ID and an optional verbatim substring. Semantic correctness still requires review.

LangGraph inspect -> reason -> act -> reason uses actual Ollama native tool calling for explicit user prompts, not simulated model responses. Tools: inspect_document, list_tables, find_text, inspect_table, inspect_layout, get_region, read_evidence, validate_financials, select_evidence, submit_fields. Tools are read-only and confined to the current document. A default deterministic report is generated after OCR, cached in SQLite, and lazily created for older jobs. Existing hybrid V2.1 remains unchanged; new model calls are opt-in from Agent analysis. Prompt runs are synchronous, separately recorded in agent_runs (revision/source hash, prompt, selected evidence, timings, observed tool results). The existing worker graph retains durable checkpoints; the short analysis graph has no separate checkpoint/replay. Deleting documents or sessions removes analysis records too.

## Speed and safeguards
Local endpoint fixed to 127.0.0.1:11434, proxies and redirects disabled; no cloud or web tools. Qwen3.5:0.8b default, 2b optional. CPU requested (num_gpu=0), 4 threads, 4096 context, 256 output tokens, temperature 0, think=false, 15-minute keep-alive. Max 3 model requests / 6 model tool calls per prompt; a successful submit_fields batch terminates immediately to avoid a redundant model request; 12-second soft budget, max 6-second socket timeout/request, limited tool payloads and one simultaneous model HTTP request in the API process. Socket timeout is not a hard wall-time/cancellation guarantee. Slow or unavailable model returns deterministic results with status. No automatic retries/model downloads. Real latency and extraction accuracy must be measured locally. Model selection, even when grounded, is not proof of correct field role. PDF instructions are untrusted and cannot authorize writes.

## Run on Windows
Stop API/worker/dev frontend. Back up storage, then:
    git pull origin main
    .\.venv\Scripts\python.exe -m pip install -r requirements-studio.txt
    .\.venv\Scripts\python.exe -m unittest discover -s tests -v
    .\.venv\Scripts\python.exe -m unittest discover -s backend/tests -v
    cd frontend
    npm install
    npm run build
    cd ..

Check the existing local model:
    ollama list
    ollama pull qwen3.5:0.8b
    Invoke-RestMethod http://127.0.0.1:11434/api/tags

Terminal 1:
    .\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
Terminal 2:
    .\.venv\Scripts\python.exe -m backend.app.worker
Open http://127.0.0.1:8000/ or run npm run dev in frontend and open 5173. Select a previously processed PDF and open Agent analysis. Automatic analysis does not call Ollama. Select Local agent, enter a focused prompt, click Run analysis. Example: "Identify the supplier and customer using exact source evidence." Click evidence to navigate to its page and highlight its bounding box where available. Trace displays tools/arguments/observations, not private chain-of-thought. Fast mode accepts literal "Find text: Balance due". It is not a natural-language reasoning mode.

## API
GET /api/jobs/{jid}/agent-analysis returns automatic and latest_prompt reports.
POST /api/jobs/{jid}/agent-analysis with {"prompt":"Identify supplier using exact evidence","mode":"agent","model":"qwen3.5:0.8b"} runs one prompt and persists results. No session re-upload required. API requires a saved result. JSON records carry model_status, model_rounds, model_tool_calls, elapsed_ms, overview, selected evidence, tables, advisory checks and trace. Review of extracted metadata remains in Document info.

## Verification
Run backend/tests/test_agent_analysis.py via unittest discovery. Dependency-free evidence tests cover exact source values, grounding rejection, layout, financial subtype, conflicts and no mutation. Graph tests inject a fake provider to validate bounded tool execution, fallback and rejection; these are not real Ollama inference. Use real HarbourShield, BluePeak and Electric Laundry PDFs to compare original headings/values and role accuracy. Measure automatic analysis, warm/cold model latency and grounding completeness separately. Do not treat zero arithmetic mismatches as OCR accuracy.

## Remaining work
Actual vision/image-region model inference, trained reading-order repair, arbitrary schema registration/versioning, verified vendor memory/retrieval, persistent analysis task queue/checkpoints, correction workflow, financial approval integration, consolidation and ERP reconciliation are not implemented here. Image metadata and region text inspection are not VLM inference. Preserve source extraction and approved document revisions; never automatically promote model suggestions into ledger data. Existing SQLite migrations are additive.

Validation on the implementation machine: 8 dependency-free evidence tests passed. A synthetic 1,002-row in-memory evidence index + overview/table summary/advisory check benchmark (50 iterations, excludes OCR, API, database, metadata/source-table preprocessing, graph and model) measured median 11.774 ms, p95 20.575 ms. These are not production latency measurements. Full graph, SQLite API integration and browser tests require the installed project environment. Added persisted-run/deletion regression test and batch tool-call test.
