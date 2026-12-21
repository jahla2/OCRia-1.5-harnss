# Patch Plan — Multi-line Header Detection + UI Consolidation

**Branch:** `feature/v4.4-agentic-reconstruction`  
**Target:** OCRia Studio v4.4  
**Problem:** Agent fails to group vertically-stacked column headers (e.g. "Our / Reference", "Type / of Trans") into single header cells. UI exposes 8 tabs including raw agent trace.

---

## Root Cause Analysis

### Problem 1 — Stacked header words not merged (highest priority)

**File:** `backend/app/spatial_tables.py` → `headings()` (line 88–111)  
**File:** `backend/app/universal_layout.py` → `row_bands()` (line 148–162)

`row_bands()` splits tokens into horizontal bands by y-center proximity (tolerance: `max(1, min(4, h×0.38))`).  
`headings()` joins adjacent tokens in the **same band** only — gap check is horizontal only.

**Result:** "Our" and "Reference" land in two separate bands → never joined → two separate 1-word columns detected instead of one "Our Reference" column header.

Same for: `Type | of Trans`, `Original Amount | Incl.GST`.

### Problem 2 — Column cut inference undercounts columns

**File:** `backend/app/universal_layout.py` → `suggest_column_cuts()` (line 493–554)

Column cuts derived from center_x gap analysis. Stacked header words share the same x-zone → contribute density to same bin → no gap detected → column count correct only if body rows are well-separated. Fails when header rows dominate the x-distribution.

### Problem 3 — Multi-line body cells not merged

**File:** `backend/app/universal_layout.py` → `build_table()` (line 196–273)

Each `row_band` = one table row. When a body cell spans two visual lines (e.g. a long reference number wrapping), `build_table()` creates two separate rows instead of one merged cell with two evidence fragments.

Flagged as `possible_multiline_or_sparse_row` in `issues[]` but not corrected automatically.

### Problem 4 — Agent prompt has no multi-line header guidance

**File:** `backend/app/agent_graph.py` → `SYSTEM` (line 21–33)

Agent prompt describes multi-line body rows but not multi-line **header** rows. Agent may misidentify first two bands as separate data rows.

### Problem 5 — UI: 8 tabs, agent trace fully exposed

**File:** `frontend/src/main.jsx` (line 219)  
**File:** `frontend/src/AgentAnalysis.jsx`

8 tabs: Document, Document info, Transactions, Agent analysis, Quality, JSON, Activity, Approval.  
Agent tab renders full execution trace, tool calls, JSON dump — not useful for document reviewers.

---

## Patch Breakdown

---

### Patch 1 — `spatial_tables.py`: vertical band merge for multi-line headers

**File:** `backend/app/spatial_tables.py`  
**Function:** `headings()` (line 88)  
**Effort:** Medium  

**What to add:** Before calling `headings()`, add a pre-pass that merges vertically stacked tokens into synthetic single-band tokens when they share the same column zone.

```python
def merge_stacked_header_tokens(group, col_width_hint=None):
    """
    Merge tokens that are vertically stacked in the same column zone.
    Two tokens are 'stacked' when:
      - Their x-centers are within half the typical column width of each other
      - Their y-centers differ by more than 1 line height (different bands)
      - There is no other token between them horizontally in the same x-zone
    Returns a flattened list where stacked tokens are joined into one
    with unioned bbox and space-joined text.
    """
```

**Algorithm:**
1. Sort tokens by x-center, then y-center
2. Group into x-zones: tokens whose x-centers are within `max(5, avg_token_width × 1.5)` of each other
3. Within each x-zone, if multiple tokens exist on different y-bands:
   - Join text top-to-bottom (space-separated)
   - Union their bboxes
   - Emit as single synthetic token with `geometry_status: "stacked_merge"`
4. Pass merged tokens to existing `headings()` logic

**Where called:**  
In `reconstruct_page()` or wherever `headings()` is called — wrap the input group with this merge pass first.

**Test case:**  
Input tokens on same page, same column zone:
```
"Our"       bbox=[100, 50, 140, 62]
"Reference" bbox=[95,  64, 145, 76]
```
Expected output: single token `"Our Reference"` bbox=[95, 50, 145, 76]

---

### Patch 2 — `universal_layout.py`: multi-line header zone detection in `build_table()`

**File:** `backend/app/universal_layout.py`  
**Function:** `build_table()` (line 196)  
**Effort:** Medium  

**What to add:** After `groups, bad = row_bands(inside)`, detect if the first N bands are part of a multi-line header zone:

```python
def detect_multiline_header_bands(groups, h, horizontals):
    """
    Returns the number of leading bands that form one logical header row.
    Criteria:
    - No horizontal rule separating them (not in `interior`)
    - Vertical gap between consecutive bands <= 1.5 × median token height
    - Together they span <= 3 × median token height total
    - At least one band per column zone (not duplicates of same y)
    Returns: int (1 = single-line header, 2+ = multi-line header)
    """
```

When `header_band_count > 1`:
- Merge those N bands into one logical header group before column assignment
- Tokens from all N bands get bucketed into columns together
- Cell text = top-to-bottom join of tokens in that column zone
- `header_status = "multiline_header_detected"`

---

### Patch 3 — `universal_layout.py`: multi-line body cell merge

**File:** `backend/app/universal_layout.py`  
**Function:** `build_table()` (line 217 — row assembly loop)  
**Effort:** Low-Medium  

**Current behavior:** Every `row_band` → one table row, even when two bands are the same logical row (e.g. a reference that wraps).

**Fix:** After initial row assembly, run a merge pass:
- For consecutive rows where one row has only 1–2 non-empty cells and the adjacent row fills the missing columns → merge as rowspan
- Trigger only when `possible_multiline_or_sparse_row` issue is present
- Merged row gets `rowspan: 2` on the spanning cell, evidence from both bands

**Gate:** Only merge when row count > expected from horizontal rules. Never merge when `len(interior) >= 2` (fully-ruled grid defines rows explicitly).

---

### Patch 4 — `agent_graph.py`: SYSTEM prompt — multi-line header instruction

**File:** `backend/app/agent_graph.py`  
**Location:** `SYSTEM` constant (line 21)  
**Effort:** Trivial  

**Add after the existing OCR correction paragraph:**

```
For multi-line column headers: tokens in adjacent horizontal bands at the same x-position belong to the same column header cell — do not treat them as separate data rows. If detect_row_issues reports baseline_spread > 6 on the first row and row_count is 1–2, the header is multi-line. Call inspect_region to view stacked tokens. Use the joined text (e.g. "Our Reference", "Type of Trans") as the column header label when selecting evidence.
```

---

### Patch 5 — `frontend/src/main.jsx` + `AgentAnalysis.jsx`: UI tab consolidation

**Files:** `frontend/src/main.jsx` (line 219), `frontend/src/AgentAnalysis.jsx`  
**Effort:** Medium  

**Goal:** 8 tabs → 4 tabs. Hide agent execution internals. Keep bbox linking.

#### New tab structure

| Tab | Label | Content |
|-----|-------|---------|
| `document` | **Document** | PDF viewer + source tables (default view) |
| `extracted` | **Extracted** | Key metadata fields + reconstructed tables + bbox-linked evidence buttons |
| `transactions` | **Transactions** | Financial rows table (clean, no debug) |
| `review` | **Review & Approve** | Approval actions + quality score + field issues |

#### Hidden / collapsed

- Agent execution trace → inside `<details>` inside Extracted tab, collapsed by default, labeled "Debug: agent execution"
- JSON view → inside `<details>` inside Review tab
- Activity log → inside `<details>` inside Review tab

#### New `Extracted` tab component

Replace `AgentAnalysis.jsx` content with cleaner `ExtractionResults.jsx`:

```jsx
// Shows:
// 1. Document type chip + confidence
// 2. Metadata fields grid: supplier / customer / dates / amounts
//    - Each field: value + EvidenceButton (links bbox on PDF)
//    - Missing fields shown as "—" with notice
// 3. Reconstructed tables section:
//    - Table role label (transaction_candidate / remittance_candidate)
//    - Row/column count
//    - Header cells as chips with bbox links
//    - "View in Transactions tab" link
// 4. <details> Debug section (collapsed):
//    - Model status, rounds, tool calls
//    - Full trace (existing Trace component)
//    - Raw JSON
```

#### Bbox display on Extracted tab

Wire `onSelect` from new Extracted tab to existing `selectAgentEvidence` handler in `main.jsx`.  
Evidence items from `selected[]` and `selected_tables[]` already carry `bbox` — no new data needed.  
When user clicks field value button → PDF viewer jumps to page + highlights bbox.

**PdfViewer already supports this** via `documentEvidence` prop and `tab==="agent"` condition at line 216 of `main.jsx`.  
Change: add `tab==="extracted"` to that condition.

---

### Patch 6 — `frontend/src/AgentAnalysis.jsx`: health check update

**File:** `frontend/src/AgentAnalysis.jsx` (line 54)  
**Effort:** Trivial  

Health check still says "Ollama" hardcoded. With DeepSeek provider, show provider name from config.

```jsx
// Before:
<strong>Ollama · {label(health.data?.status||"checking")}</strong>

// After:
<strong>{label(health.data?.provider||"ollama")} · {label(health.data?.status||"checking")}</strong>
```

Requires backend `GET /api/agent/health` to include `provider` field. Add to health endpoint response.

---

## Implementation Order

| # | Patch | File(s) | Effort | Value |
|---|-------|---------|--------|-------|
| 1 | Multi-line header merge (pre-pass) | `spatial_tables.py` | M | ⭐⭐⭐ Fixes root cause |
| 2 | Multi-line header zone in build_table | `universal_layout.py` | M | ⭐⭐⭐ Fixes root cause |
| 3 | SYSTEM prompt addition | `agent_graph.py` | XS | ⭐⭐ Immediate improvement |
| 4 | Health check provider label | `AgentAnalysis.jsx` + health endpoint | XS | ⭐ Polish |
| 5 | UI tab consolidation (4 tabs) | `main.jsx`, `AgentAnalysis.jsx` | M | ⭐⭐ UX |
| 6 | Multi-line body cell merge | `universal_layout.py` | M | ⭐⭐ Edge cases |

**Do Patches 1 + 2 + 3 first** — they fix the actual detection failure.  
**Patches 5 + 6** are UX and robustness — do after backend is confirmed working on test documents.

---

## Test Cases

After patches 1–3, re-run against the statement document from the screenshot:

| Scenario | Expected result |
|----------|----------------|
| "Our / Reference" stacked header | Single column `Our Reference`, role=`reference` |
| "Type / of Trans" stacked header | Single column `Type of Trans`, role=`activity` |
| "Original Amount / Incl.GST" stacked header | Single column `Original Amount Incl.GST`, role=`invoice_amount` |
| Body row with wrapped reference number | Single row with merged evidence, not two sparse rows |
| Agent `detect_row_issues` on first row | `baseline_spread` flagged → agent uses inspect_region → identifies multi-line header |
| Extracted tab field click | PDF viewer jumps to page, highlights bbox |

---

## Files Changed Summary

```
backend/app/spatial_tables.py       — Patch 1: merge_stacked_header_tokens()
backend/app/universal_layout.py     — Patch 2: detect_multiline_header_bands()
                                    — Patch 6: multi-line body cell merge pass
backend/app/agent_graph.py          — Patch 3: SYSTEM prompt addition
frontend/src/main.jsx               — Patch 5: 4-tab structure
frontend/src/AgentAnalysis.jsx      — Patch 4: provider label
                                    — Patch 5: collapse trace into debug details
frontend/src/ExtractionResults.jsx  — Patch 5: new clean extracted tab component (new file)
```

---

## Notes

- `merge_stacked_header_tokens` must be **non-destructive** — original token evidence IDs preserved. Merged token carries `evidence` list from all source tokens for bbox linking.
- Never merge tokens from **different column zones** (would corrupt column assignment).
- All changes are pre-LLM (deterministic) — agent sees cleaner candidates, still validates via tool calls.
- `review_required: true` stays on all candidates — no auto-approval.
