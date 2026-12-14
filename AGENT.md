# Offline document intelligence agent

The agent consumes native.json produced by LiteParse/OCRia. It never reruns OCR, never changes native.json, never rewrites amounts or text, and uses only Python's standard library. The default rules mode needs no LLM, GPU or network. LayoutNet remains authoritative; alternate reading order is a proposal until explicitly approved.

## Run

    python harness.py "E:\RECS_Data\test 3\Electric Laundry\Electric Laundry Repair 1.pdf" --profile agent_fast

agent_fast retains 250 DPI, native blocks and the rules agent, but turns off optional repeated Markdown/word-box passes and image previews. Use baseline if previews are required. Existing profiles retain their prior settings. Use --agent off for a control run with exactly the same OCR settings.

    python harness.py input --profile agent_fast --agent off --repeat 3
    python harness.py input --profile agent_fast --agent rules --repeat 3

To analyze an existing native.json without running OCR again:

    python document_agent.py analyze "output/<run>/<document>/native.json"

The resulting intelligent.json contains native/proposed/selected block order, geometry, observed column edges, original table cell data, table validation flags, repeated-header continuation candidates, document classification evidence and independent agent timing. The selected block text is a block-text view, not a substitute for native page text; table blocks without a text field are represented as tab-separated native cells; grid fallback and code preserve their native lines. Cross-page links are suggestions, not automatic row merging. Empty padding cells with no bounding box are valid. Unresolved native grids are flagged for review. No table detector is rerun and no missing cells are hallucinated.

## Explicit memory approval

Inspect intelligent.json and the original page before approving. For example:

    python document_agent.py approve "output/<run>/<document>/intelligent.json" --page 1 --order proposed --scope local

To approve the original ordering use --order native. A matching fingerprint activates that approved ordering in future runs. Memory uses SQLite and scoped SHA-256 fingerprints of normalized geometry, first text anchors and table headers; it intentionally abstains when layout or anchors differ. It is not an exact supplier identity guarantee. Use a separate --memory-scope for every customer/dataset, and optionally --memory-db for physical isolation. No unreviewed results are stored; no raw document text is persisted in the DB. The local database folder is ignored by Git. Do not use public GitHub for customer data.

## Optional semantic AI

Install Ollama separately and run:

    ollama pull qwen3.5:0.8b
    python harness.py input --profile agent_fast --agent hybrid

Optional: --agent-model qwen3.5:2b (pull it first). Rules-only stays default. Hybrid makes at most one request per document when classification is uncertain or layout validation flags exist. Uses fixed loopback API, no proxies/redirects, no tools, bounded input, 4096 context, 128 output tokens, no thinking, temperature 0, CPU-only num_gpu=0, 4 threads, 15-minute keep-alive, 8-second socket timeout (not a hard end-to-end deadline). Output schema is constrained and checked against real block IDs. Model proposals are advisory; they never change selected order, text, cell values or saved memory. Missing Ollama/model or invalid output is recorded without failing OCR. First model load may be slow. For strict offline deployment disconnect external networking after model setup, disable Ollama cloud features and verify runtime logs. No automatic model download occurs in the agent.

## Accuracy and latency

Use independent human labels, not OCR confidence or agent proposals. The normal harness still scores original native page text using CER/WER. Add a reading_order object to the existing ground truth JSON, e.g. {"pages":{"1":"verified text"},"reading_order":{"1":["p1:b0","p1:b2","p1:b1"]}}. IDs must be a complete permutation of the actual page's block IDs. Agent reports native, proposed and selected exact and pairwise accuracy. This is reading-order evaluation conditional on detected blocks; it does not measure missing blocks, table detection or recognition accuracy.

For tables, manually verify cells, headers, row/column spans, amounts and continuation candidates; no claimed table F1/IoU without independent labels. Use same DPI/features/documents for A/B comparison, separate cold and warm inference, inspect result.json agent_seconds and summary.json results. Target minimal rules overhead and no accuracy regression; no measured local latency or accuracy guarantees. Spatial algorithm intentionally handles only clear two-column gutters, abstains on RTL/mixed pages, table-bearing regions and uncertain geometry. Approved memory can still collide or become stale; verify selected order before production use. AI is not a layout detector or a source of new values.

## Tests

    python -m unittest discover -s tests

Agent tests are synthetic and use only Python stdlib: python -m unittest discover -s tests -p test_document_agent.py. No OCR model required for those tests.

Official references:
- https://developers.llamaindex.ai/liteparse/guides/extraction/
- https://docs.ollama.com/api/chat
- https://docs.ollama.com/capabilities/structured-outputs
- https://ollama.com/library/qwen3.5
