"""Local OCRia Nano 1.5 evaluation harness; no remote document APIs."""
import argparse
import hashlib
import io
import json
import os
import platform
import shutil
import subprocess
import sys
import time
import unicodedata
import uuid
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path
from statistics import mean

from PIL import Image, ImageDraw
from rapidfuzz.distance import Levenshtein

ROOT = Path(__file__).resolve().parent
EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
FEATURES = {
    "extract_images": "--extract-images",
    "extract_blocks": "--extract-blocks",
    "extract_vector_graphics": "--extract-vector-graphics",
    "extract_annotations": "--extract-annotations",
    "extract_form_fields": "--extract-form-fields",
    "extract_structure_tree": "--extract-structure-tree",
    "extract_content_bounds": "--extract-content-bounds",
    "extract_text_metadata": "--extract-text-metadata",
    "extract_xfa_packets": "--extract-xfa-packets",
    "complexity": "--complexity",
    "preserve_small_text": "--preserve-small-text",
    "keep_headers_footers": "--keep-headers-footers",
}


def write_json(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temp.replace(path)


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def normalize(text):
    # Keep case, punctuation and numbers; collapse layout whitespace.
    return " ".join(unicodedata.normalize("NFC", text).split())


def errors(expected, actual):
    ref, hyp = normalize(expected), normalize(actual)
    return {
        "char_edits": Levenshtein.distance(ref, hyp),
        "ref_chars": len(ref),
        "word_edits": Levenshtein.distance(ref.split(), hyp.split()),
        "ref_words": len(ref.split()),
    }


def aggregate(rows):
    if not rows:
        return None
    totals = {k: sum(r[k] for r in rows) for k in ("char_edits", "ref_chars", "word_edits", "ref_words")}
    for rate, edits, count in (("cer", "char_edits", "ref_chars"), ("wer", "word_edits", "ref_words")):
        totals[rate] = totals[edits] / totals[count] if totals[count] else None
    totals["character_accuracy_pct"] = (
        max(0.0, 100 * (1 - totals["cer"])) if totals["cer"] is not None else None
    )
    totals["evaluated_pages"] = len(rows)
    return totals


def rect_xyxy(rect):
    if not isinstance(rect, dict):
        return None
    if all(k in rect for k in ("x", "y", "width", "height")):
        x, y, w, h = (float(rect[k]) for k in ("x", "y", "width", "height"))
        return [x, y, x+w, y+h]
    if all(k in rect for k in ("left", "top", "right", "bottom")):
        return [float(rect[k]) for k in ("left", "top", "right", "bottom")]
    return None


def pixel_rect(rect, page, size):
    box = rect_xyxy(rect)
    if box is None:
        return None
    sx, sy = size[0] / page["width"], size[1] / page["height"]
    return [round(v * (sx if i % 2 == 0 else sy)) for i, v in enumerate(box)]


def draw_page(page, image_bytes, out):
    n = page["page"]
    image = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    image.save(out / f"page_{n:04d}.png")
    boxes = []
    layers = {
        "text": image.copy(),
        "layout": image.copy(),
        "cells": image.copy(),
    }
    def add(layer, rect, text=None, confidence=None, kind=None):
        xy = pixel_rect(rect, page, image.size)
        if xy is None or xy[2] < xy[0] or xy[3] < xy[1]:
            return
        draw = ImageDraw.Draw(layers[layer])
        color = {"text": "#e62828", "layout": "#125ac4", "cells": "#128148"}[layer]
        draw.rectangle(xy, outline=color, width=2)
        boxes.append({"layer": layer, "kind": kind, "text": text, "confidence": confidence,
                      "bbox_points_xyxy": rect_xyxy(rect), "bbox_pixels_xyxy": xy})
    for item in page.get("text_items", []):
        add("text", item, item.get("text"), item.get("confidence"))
    for block in page.get("blocks") or []:
        add("layout", block.get("bbox"), block.get("text"), kind=block.get("kind"))
        for row in [block.get("header") or []] + (block.get("rows") or []):
            for cell in row:
                add("cells", cell.get("bbox"), cell.get("text"), kind=block.get("kind"))
    paths = {"original": f"pages/page_{n:04d}.png"}
    for key, layer in layers.items():
        name = f"page_{n:04d}_{key}.png"
        layer.save(out / name)
        paths[key] = "pages/" + name
    return {"width_pixels": image.width, "height_pixels": image.height,
            "paths": paths, "boxes": boxes}


def executable():
    # Prefer lit installed in this interpreter's environment.
    _bin = "lit.exe" if os.name == "nt" else "lit"
    _base = Path(sys.executable).parent
    # On Windows, pip installs scripts into Scripts/ subdir, not beside python.exe
    local = next((p for p in (_base / _bin, _base / "Scripts" / _bin) if p.exists()), None)
    found = str(local) if local else shutil.which("lit")
    if not found:
        raise RuntimeError("lit not found. Install requirements in the active virtual environment.")
    return found


def invoke(args, cfg, log):
    env = os.environ.copy()
    env["ORT_INTRA_OP_NUM_THREADS"] = str(cfg["ort_threads"])
    start = time.perf_counter()
    try:
        p = subprocess.run([executable(), *map(str, args)], env=env, capture_output=True,
                           encoding="utf-8", errors="replace", timeout=cfg["timeout_seconds"])
    except subprocess.TimeoutExpired as exc:
        log.write_text("LiteParse timed out.\n", encoding="utf-8")
        raise RuntimeError("LiteParse timed out") from exc
    elapsed = time.perf_counter() - start
    log.write_text(p.stdout + "\n--- STDERR ---\n" + p.stderr, encoding="utf-8")
    if p.returncode != 0:
        raise RuntimeError(f"LiteParse exit {p.returncode}; see {log.name}")
    return elapsed


def base_args(source, cfg, target):
    args = ["parse", str(source), "--ocr-backend", cfg["backend"], "--dpi", cfg["dpi"],
            "--num-workers", cfg["num_workers"], "--max-pages", cfg["max_pages"]]
    if target:
        args += ["--target-pages", target]
    return args


def file_hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_file(source, out, cfg, target, truth_path):
    out.mkdir(parents=True, exist_ok=False)
    start = time.perf_counter()
    native_path = out / "native.json"
    args = base_args(source, cfg, target)
    args += ["--format", "json", "-o", native_path]
    for name, flag in FEATURES.items():
        if cfg.get(name):
            args.append(flag)
    if cfg.get("extract_images"):
        images = out / "images"
        images.mkdir()
        args += ["--image-output-dir", images]
    parse_s = invoke(args, cfg, out / "parse.log")
    native = read_json(native_path)
    pages = native["pages"]
    if not pages:
        raise RuntimeError("No parsed pages returned")
    if native.get("page_errors"):
        raise RuntimeError("Native output contains page errors")
    truth = read_json(truth_path) if truth_path.is_file() else {}
    truth_pages = truth.get("pages", {})
    if not isinstance(truth_pages, dict) or any(not isinstance(v, str) for v in truth_pages.values()):
        raise ValueError("Ground truth must have a pages object mapping page numbers to strings")
    evaluated = []
    page_results = []
    for page in pages:
        items = page.get("text_items", [])
        confidence = [x["confidence"] for x in items if isinstance(x.get("confidence"), (float, int))]
        n = page["page"]
        score = errors(truth_pages[str(n)], page.get("text", "")) if str(n) in truth_pages else None
        if score is not None:
            evaluated.append(score)
        blocks = page.get("blocks") or []
        page_results.append({"page": n, "text_item_count": len(items),
            "ocr_confidence_count": len(confidence), "mean_ocr_confidence": mean(confidence) if confidence else None,
            "block_count": len(blocks), "table_count": sum(b.get("kind") in ("table", "merged_table") for b in blocks),
            "accuracy": aggregate([score]) if score is not None else None})
    (out / "text.txt").write_text("\n\n".join(p.get("text", "") for p in pages), encoding="utf-8")
    extra = {}
    agent_result = None
    if cfg.get("agent", {}).get("enabled", False):
        from document_agent import analyze, evaluate
        agent_start = time.perf_counter()
        try:
            agent_result = analyze(native, cfg["agent"])
            agent_result["reading_order_evaluation"] = evaluate(agent_result, truth)
            from intelligence.quality import evaluate_fields
            agent_result["canonical"]["field_evaluation"] = evaluate_fields(agent_result["canonical"], truth)
            write_json(out / "intelligent.json", agent_result)
            write_json(out / "canonical.json", agent_result["canonical"])
        except Exception as exc:
            agent_result = {"error": type(exc).__name__, "status": "error"}
            write_json(out / "intelligent.json", agent_result)
        extra["agent_seconds"] = time.perf_counter() - agent_start
    if cfg["markdown"]:
        margs = base_args(source, cfg, target) + ["--format", "markdown", "-o", out / "document.md",
                                                    "--image-mode", "off"]
        for name in ("preserve_small_text", "keep_headers_footers"):
            if cfg.get(name):
                margs.append(FEATURES[name])
        extra["markdown_seconds"] = invoke(margs, cfg, out / "markdown.log")
    if cfg["screenshots"]:
        shot_start = time.perf_counter()
        # Documented Python API, using the same DPI as native JSON parsing.
        os.environ["ORT_INTRA_OP_NUM_THREADS"] = str(cfg["ort_threads"])
        from liteparse import LiteParse
        shot_dir = out / "pages"
        shot_dir.mkdir()
        lookup = {p["page"]: p for p in pages}
        summaries = {p["page"]: p for p in page_results}
        parser = LiteParse(dpi=cfg["dpi"], ocr_backend=cfg["backend"])
        for n in lookup:
            shots = parser.screenshot(str(source), page_numbers=[n])
            if len(shots) != 1 or shots[0].page_num != n:
                raise RuntimeError(f"Missing or mismatched screenshot for page {n}")
            summaries[n]["visualization"] = draw_page(lookup[n], bytes(shots[0].image_bytes), shot_dir)
        extra["screenshot_and_overlay_seconds"] = time.perf_counter() - shot_start
    if cfg.get("word_boxes"):
        word_start = time.perf_counter()
        os.environ["ORT_INTRA_OP_NUM_THREADS"] = str(cfg["ort_threads"])
        from liteparse import LiteParse
        word_opts = dict(ocr_backend=cfg["backend"], dpi=cfg["dpi"], num_workers=cfg["num_workers"],
                         max_pages=cfg["max_pages"], emit_word_boxes=True,
                         preserve_very_small_text=cfg.get("preserve_small_text", False))
        if target:
            word_opts["target_pages"] = target
        word_result = LiteParse(**word_opts).parse(str(source))
        word_pages = []
        for page in word_result.pages:
            words = [{"text": word.text, "x": word.x, "y": word.y, "width": word.width,
                      "height": word.height, "text_item_index": i}
                     for i, item in enumerate(page.text_items) for word in (item.words or [])]
            word_pages.append({"page": page.page_num, "words": words})
        write_json(out / "word_boxes.json", {"coordinate_space": "top-left PDF points", "native_json_sha256": file_hash(native_path), "pages": word_pages})
        extra["word_boxes_seconds"] = time.perf_counter() - word_start
    # Optional refinement uses already-generated words; never triggers an extra OCR pass.
    if agent_result and "canonical" in agent_result and cfg.get("word_boxes"):
        refinement_start=time.perf_counter()
        from intelligence.quality import audit
        try:
            import copy
            refined=copy.deepcopy(agent_result["canonical"])
            audit(refined,agent_result["pages"],native,read_json(out/"word_boxes.json"))
            agent_result["canonical"]=refined
            agent_result["review_required"]=refined["review_required"]
        except (ValueError,KeyError,TypeError) as exc:
            agent_result["geometry_refinement_error"]=type(exc).__name__
        write_json(out/"intelligent.json",agent_result)
        write_json(out/"canonical.json",agent_result["canonical"])
        extra["geometry_refinement_seconds"]=time.perf_counter()-refinement_start
    if agent_result and "canonical" in agent_result:
        export_start=time.perf_counter()
        from intelligence.exports import export_csv,export_svg,overlay_png
        export_csv(out/"transactions.csv",agent_result["canonical"])
        if cfg["screenshots"]:
            export_svg(out/"canonical_previews",agent_result["canonical"],agent_result["pages"])
            overlay_png(out/"canonical_previews",agent_result["canonical"],agent_result["pages"],out/"pages")
        extra["agent_export_seconds"]=time.perf_counter()-export_start
    result = {
        "schema_version": 1, "status": "ok", "source": source.name, "source_sha256": file_hash(source),
        "model": "OCRia-nano-1.5" if cfg["backend"] == "ocria-nano" else "Tesseract",
        "runtime": "CPU", "liteparse_version": version("liteparse"), "config": cfg,
        "target_pages": target, "parsed_pages": len(pages), "parse_wall_seconds": parse_s,
        "pages_per_second": len(pages) / parse_s, "seconds_per_page": parse_s / len(pages),
        "total_wall_seconds": time.perf_counter() - start, "extra_timings": extra,
        "accuracy": aggregate(evaluated), "ground_truth_pages": len(truth_pages),
        "native_json": "native.json", "plain_text": "text.txt",
        "intelligent_json": "intelligent.json" if agent_result is not None else None,
        "canonical_json": "canonical.json" if agent_result is not None and "canonical" in agent_result else None,
        "agent_status": ("error" if "error" in agent_result else "ok") if agent_result is not None else "disabled",
        "agent_seconds": extra.get("agent_seconds"),
        "agent_review_required": agent_result.get("review_required") if agent_result else None,
        "canonical_status": agent_result.get("canonical",{}).get("status") if agent_result else None,
        "transactions_csv": "transactions.csv" if agent_result and "canonical" in agent_result else None,
        "agent_memory_hits": agent_result.get("memory", {}).get("hits") if agent_result else None,
        "word_boxes_json": "word_boxes.json" if cfg.get("word_boxes") else None,
        "markdown": "document.md" if cfg["markdown"] else None, "pages": page_results,
    }
    write_json(out / "result.json", result)
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("source", type=Path, nargs="?", default=ROOT / "input")
    ap.add_argument("--config", type=Path, default=ROOT / "config.json")
    ap.add_argument("--profile", default="baseline")
    ap.add_argument("--output", type=Path, default=ROOT / "output")
    ap.add_argument("--truth", type=Path, default=ROOT / "ground_truth")
    ap.add_argument("--dpi", type=int)
    ap.add_argument("--workers", type=int)
    ap.add_argument("--ort-threads", type=int)
    ap.add_argument("--backend", choices=["ocria-nano", "tesseract"])
    ap.add_argument("--pages", help="LiteParse page selection, e.g. 1-3,5")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--no-previews", action="store_true")
    ap.add_argument("--no-word-boxes", action="store_true")
    ap.add_argument("--agent", choices=["off", "rules", "hybrid"], help="Local document intelligence mode")
    ap.add_argument("--agent-model", choices=["qwen3.5:0.8b", "qwen3.5:2b"])
    ap.add_argument("--memory-scope", help="Isolate approved templates by customer or test dataset")
    ap.add_argument("--memory-db", type=Path)
    args = ap.parse_args()
    cfg = read_json(args.config)
    profiles = cfg.pop("profiles")
    if args.profile not in profiles:
        ap.error("Unknown profile: " + args.profile)
    cfg.update(profiles[args.profile])
    for key, val in (("dpi", args.dpi), ("num_workers", args.workers),
                     ("ort_threads", args.ort_threads), ("backend", args.backend)):
        if val is not None:
            cfg[key] = val
    from document_agent import DEFAULTS as AGENT_DEFAULTS
    agent_cfg = dict(AGENT_DEFAULTS, **cfg.get("agent", {}))
    if args.agent:
        agent_cfg["enabled"] = args.agent != "off"
        if agent_cfg["enabled"]:
            agent_cfg["mode"] = args.agent
    if args.agent_model:
        agent_cfg["model"] = args.agent_model
    if args.memory_scope:
        agent_cfg["scope"] = args.memory_scope
    if args.memory_db:
        agent_cfg["memory_db"] = str(args.memory_db.resolve())
    cfg["agent"] = agent_cfg
    if agent_cfg["enabled"]:
        cfg["extract_blocks"] = True
    if args.no_previews:
        cfg["screenshots"] = cfg["markdown"] = False
    if args.no_word_boxes:
        cfg["word_boxes"] = False
    if any(not isinstance(cfg[k], int) or cfg[k] < 1 for k in
           ("dpi", "num_workers", "ort_threads", "max_pages", "timeout_seconds")) or args.repeat < 1:
        ap.error("DPI, worker/thread counts, limits and repeats must be positive integers")
    src = args.source.resolve()
    if src.is_file():
        root, sources = src.parent, [src] if src.suffix.lower() in EXTENSIONS else []
    elif src.is_dir():
        root, sources = src, sorted(p for p in src.rglob("*") if p.is_file() and p.suffix.lower() in EXTENSIONS)
    else:
        ap.error("Source does not exist: " + str(src))
    if not sources:
        ap.error("No supported PDF/image files found")
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + uuid.uuid4().hex[:8]
    run = args.output.resolve() / run_id
    run.mkdir(parents=True)
    summary = {"run_id": run_id, "profile": args.profile, "config": cfg,
               "host": {"platform": platform.platform(), "cpu": platform.processor(),
                        "logical_cpus": os.cpu_count(), "python": platform.python_version()},
               "liteparse_version": version("liteparse"), "results": []}
    for source in sources:
        rel = source.relative_to(root)
        truth = args.truth.resolve() / rel.with_suffix(rel.suffix + ".json")
        for repeat in range(1, args.repeat + 1):
            out = run / rel.parent / (rel.name + f"_r{repeat}")
            try:
                result = parse_file(source, out, cfg, args.pages, truth)
                row = {k: result[k] for k in ("status", "parsed_pages", "parse_wall_seconds",
                                             "pages_per_second", "accuracy", "agent_status", "agent_seconds", "agent_memory_hits", "agent_review_required")}
            except Exception as exc:
                row = {"status": "error", "error": str(exc)}
                write_json(out / "result.json", row)
            row.update(source=rel.as_posix(), repeat=repeat, result_json=(out / "result.json").relative_to(run).as_posix())
            summary["results"].append(row)
            write_json(run / "summary.json", summary)
            print(f'{row["status"]}: {rel} (repeat {repeat})', flush=True)
    good = [r for r in summary["results"] if r["status"] == "ok"]
    summary["successful_runs"] = len(good)
    summary["failed_runs"] = len(summary["results"]) - len(good)
    summary["overall_pages_per_second"] = (sum(r["parsed_pages"] for r in good) /
        sum(r["parse_wall_seconds"] for r in good)) if good else None
    # Repetitions are performance trials; report accuracy per document/trial, not a pooled duplicate score.
    write_json(run / "summary.json", summary)
    print("Results:", run / "summary.json")
    return int(summary["failed_runs"] > 0)


if __name__ == "__main__":
    raise SystemExit(main())
