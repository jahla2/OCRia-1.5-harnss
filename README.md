# OCRia-nano-1.5 CPU testing harness

Standalone Python runner for LlamaIndex LiteParse and OCRia-nano-1.5. It uses the official CLI for lossless native JSON exports and the Python API for page screenshots. No cloud OCR service, GPU, or API key is required. The first installation downloads model files and ONNX Runtime.

## Setup (Windows PowerShell)

    git clone https://github.com/jahla2/OCRia-1.5-harnss.git
    cd OCRia-1.5-harnss
    py -3.12 -m venv .venv
    .\.venv\Scripts\python.exe -m pip install -r requirements.txt
    .\.venv\Scripts\lit.exe models pull ocria-nano
    .\.venv\Scripts\lit.exe models list
    .\.venv\Scripts\python.exe -m unittest discover -s tests
    .\.venv\Scripts\python.exe make_sample.py
    .\.venv\Scripts\python.exe harness.py input

Linux / WSL: use python3 -m venv .venv, source .venv/bin/activate, pip install -r requirements.txt, lit models pull ocria-nano, then python make_sample.py and python harness.py input. Python 3.10+ is supported; 3.12 is suggested. On Windows, use py -3.11 or another installed supported version if needed.

LiteParse 2.23.4 is pinned (2026-12-12 release), and 2.23+ uses Nano 1.5. The official model installer verifies downloads. If upgrading from Nano 1.0, pull again. Do not install torch/CUDA for this harness. Model weights are separately licensed under modified OpenRAIL; review the model repository's LICENSE before commercial deployment.

## Test real documents

Place PDFs or images in input/ (subdirectories are supported). The repository is public: never commit customer data, ground truth, logs, OCR output or model weights. These locations are ignored by Git. For other locations outside the repository, provide an absolute path. Do not commit sensitive files under arbitrary names.

    python harness.py input --profile baseline
    python harness.py input/invoice.pdf --pages 1-3
    python harness.py input --profile speed --repeat 3
    python harness.py input --profile quality --repeat 3
    python harness.py input --profile cpu_single
    python harness.py input --dpi 250 --workers 2 --ort-threads 1 --repeat 3 --no-previews --no-word-boxes
    python harness.py input --backend tesseract --dpi 250 --no-previews --no-word-boxes

Commands assume the virtual environment is active; otherwise replace python with the venv executable. Run each profile on identical documents and page selections. Compare profiles on representative scanned invoices, bank statements, dense tables, rotated images, and digital PDFs separately.

## Configuration

config.json is the harness configuration, not a native LiteParse configuration.

- Baseline: 250 DPI (official Nano default), 4 page workers, 1 ONNX intra-op thread, keep tiny text and running headers, all supported extraction flags listed in config, preview exports on.
- Speed: 200 DPI with optional extraction and preview work reduced; layout blocks remain enabled.
- Quality: 300 DPI, full baseline exports.
- CPU single: baseline with one page worker.

250 DPI is documented; the worker/thread settings and alternative DPIs are experiment starting points, not vendor-certified optima. Use identical extraction settings and --no-previews --no-word-boxes to isolate DPI/worker effects. ORT_INTRA_OP_NUM_THREADS is documented for avoiding oversubscription when running multiple processes; its effect on your installed runtime should be measured. OCRia routes scripts automatically; no Tesseract language parameter or arbitrary detector thresholds are passed. LayoutNet comes from the installed model package.

## Output

Each invocation writes a fresh output/<run_id>/summary.json, updated after every document/trial. Each document/trial contains:
- native.json: unmodified LiteParse JSON including text_items (coordinates, optional confidence), layout blocks in reading order, table cells/spans, images and enabled PDF extraction metadata.
- result.json: run settings, hash, timing, accuracy (if references exist), per-page item counts, confidence summaries and image paths / pixel boxes.
- text.txt, optional document.md (separate parse), parse.log and optional markdown.log.
- word_boxes.json: optional Python API per-word coordinates (not included in native CLI JSON by design). This is a separate parse; its text-item indices refer to that parse, not native.json. Disable with --no-word-boxes. XFA packets are included in native JSON when present and enabled.
- pages/: source page PNG, text (red), layout (blue), and table-cell (green) overlays. These are page screenshots, not the detector's internal tensors. Coordinates are top-left PDF points; pixels are scaled using actual screenshot dimensions. Axis-aligned rectangles are not raw detector polygons.
- images/: extracted embedded raster images, if present.

Native text has no OCR confidence. OCR confidence is not measured accuracy. Native JSON is authoritative for optional fields; absent metadata means not exposed or not present on the source. Markdown and word boxes use separate inference calls; their timings and screenshot timing are separate from JSON parse wall time. Parse wall time includes CLI startup, document rendering, selected feature extraction and JSON writing. Each repeat starts a new CLI process; this measures cold-process end-to-end latency, not warm server throughput. Screenshot API runs separately and is not covered by the CLI timeout. Compare with production only after a warm-service benchmark. A failed file is recorded and other files continue; the process exits nonzero if any failed.

## Accuracy

Create a UTF-8 JSON reference in ground_truth/ matching the relative input path plus .json (including the original extension). For input/invoice.pdf use ground_truth/invoice.pdf.json; for input/scans/a.png use ground_truth/scans/a.png.json.

    {"pages": {"1": "Invoice No INV-001\nTotal 56.00", "2": "Manually transcribed page two"}}

Use verified page transcriptions, not OCR output. Only matching pages are evaluated. CER/WER are Levenshtein edit distance divided by the reference character/word count, aggregated over evaluated pages. Whitespace is collapsed; case, numbers and punctuation are preserved. Rates are fractions, may exceed 1, and are null for a zero reference denominator. Character accuracy is max(0, 1-CER)*100. Without ground truth, accuracy is null. Repeated trials keep separate scores. These metrics evaluate serialized page text (including reading order), not semantic field extraction or table cell correctness. Inspect cell boxes and rows manually; add independently annotated cell/grid and geometry labels before claiming table accuracy or detection IoU.

The sample is a generated image-only PDF, useful for a smoke test but not evidence of production accuracy. Digital PDFs may use the embedded text layer even with OCR enabled. For OCR-only tests use actual image-only documents or rasterize digital PDF pages before testing; do not mislabel digital text extraction as OCR accuracy.

## Sources

- Launch: https://www.llamaindex.ai/blog/introducing-ocria-nano-1-5
- Model and installation: https://developers.llamaindex.ai/liteparse/guides/ocria-nano/
- CLI: https://developers.llamaindex.ai/liteparse/cli-reference/
- Bounding boxes: https://developers.llamaindex.ai/liteparse/guides/visual-citations/
- Extracted layout features: https://developers.llamaindex.ai/liteparse/guides/extraction/
- Python version: https://pypi.org/project/liteparse/2.23.4/
- Model card and license: https://huggingface.co/llamaindex/OCRia-nano
- Upstream code and CPU thread tuning: https://github.com/run-llama/liteparse

Validation status: authored against published documentation. Real model inference and local hardware performance must be verified by running the commands above.

## Offline document intelligence agent

The rules agent runs by default; use `--profile agent_fast` for a single OCR parse with layout extraction and local memory. Use `--agent off` for a control or `--agent hybrid` for optional Ollama advice. See [AGENT.md](AGENT.md) for setup, approval, scope isolation and benchmarks.

## V2 statement recovery

See [V2.md](V2.md). The agent now exports canonical.json with candidate transactions, source evidence, semantic headers, cross-page recovery and Decimal balance validation.

## V2.1 quality and exports

See [V2.1.md](V2.1.md) for evidence-level geometry, transaction completeness, review status, CSV and visual overlays.

## V3.0 Studio foundation

[Local FastAPI + LangGraph + SQLite setup](docs/V3_STUDIO.md). Existing harness stays supported. Install requirements-studio.txt for the optional backend.

## React Studio UI

[Run the React + PDF.js review studio](docs/V3.1_REACT.md) using the existing local FastAPI, LangGraph worker and SQLite storage.

## Whole-document view

[V3.1.1 complete document extraction](docs/V3.1.1_DOCUMENT.md): Studio full profile, native text, layout and embedded images, separate from financial transactions.

## Session and document deletion

[Delete Studio records and stored files safely](docs/V3.1.2_DELETE.md).

## Multi-vendor workspaces

[Optional session names and document-level metadata](docs/V3.1.3_WORKSPACES.md).

## Source-first review

[Source tables and document information](docs/V3.1.4_SOURCE_VIEW.md).

## V4 local document agent

[Evidence-grounded analysis, local model tools and testing](docs/V4_AGENT.md).

## Automatic document intelligence

[V4.2 automatic extraction enrichment](docs/V4.2_AUTOMATIC.md).
