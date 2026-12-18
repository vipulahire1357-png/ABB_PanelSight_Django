"""Accuracy evaluation of PerceptionResult JSON files against human ground truth.

Ground truth manifest (see dataset_manifest.example.json):
[{"acquisition_id": "...", "truth": {"device_id": "BAR1" | null,
   "upper": [{"text": "-BAR1-1" | null, "bbox": [x0, y0, x1, y1]}], "lower": [...]}}]
Predictions: a directory of PerceptionResult JSON files (any file name).

Metrics: device-ID exact match, ferrule detection precision/recall (IoU >= threshold, row-agnostic),
row assignment accuracy, case-sensitive exact OCR match on matched ferrules, and hallucination
rate (text predicted where the truth is unreadable/null). No PASS/FAIL is computed.

Usage: python -m validation.evaluate manifest.json predictions_dir [--iou 0.5]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from inspection_engine.coordinates import iou
from inspection_engine.schemas import PerceptionResult


def _truth_ferrules(truth: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for row in ("upper", "lower"):
        for f in truth.get(row, []):
            out.append({"text": f.get("text"), "bbox": tuple(f["bbox"]), "row": row})
    return out


def score(result: PerceptionResult, truth: dict[str, Any], iou_threshold: float = 0.5) -> dict[str, Any]:
    preds = [f for f in result.ferrules.all() if f.bbox is not None]
    gts = _truth_ferrules(truth)
    pairs = sorted(((iou(p.bbox, g["bbox"]), pi, gi) for pi, p in enumerate(preds) for gi, g in enumerate(gts)),
                   reverse=True)
    used_p, used_g, matches = set(), set(), []
    for value, pi, gi in pairs:
        if value < iou_threshold:
            break
        if pi in used_p or gi in used_g:
            continue
        used_p.add(pi)
        used_g.add(gi)
        matches.append((preds[pi], gts[gi]))
    readable = [(p, g) for p, g in matches if g["text"] is not None]
    unreadable = [(p, g) for p, g in matches if g["text"] is None]
    dev_pred = result.device.device_id.text if result.device and result.device.device_id else None
    return {
        "acquisition_id": result.acquisition_id,
        "status": result.status.value,
        "device_id_exact": dev_pred == truth.get("device_id"),
        "true_ferrules": len(gts), "predicted_ferrules": len(preds), "matched": len(matches),
        "row_correct": sum(1 for p, g in matches if p.row.value == g["row"]),
        "ocr_exact": sum(1 for p, g in readable if p.text == g["text"]),
        "ocr_null": sum(1 for p, g in readable if p.text is None),
        "ocr_readable_truth": len(readable),
        "hallucinated_text": sum(1 for p, g in unreadable if p.text is not None),
        "unreadable_truth": len(unreadable),
    }


def aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    def ratio(a, b):
        return round(a / b, 4) if b else None
    total = {k: sum(r[k] for r in rows) for k in ("true_ferrules", "predicted_ferrules", "matched", "row_correct",
                                                  "ocr_exact", "ocr_null", "ocr_readable_truth",
                                                  "hallucinated_text", "unreadable_truth")}
    return {
        "images": len(rows),
        "device_id_exact_rate": ratio(sum(r["device_id_exact"] for r in rows), len(rows)),
        "ferrule_recall": ratio(total["matched"], total["true_ferrules"]),
        "ferrule_precision": ratio(total["matched"], total["predicted_ferrules"]),
        "row_accuracy": ratio(total["row_correct"], total["matched"]),
        "ocr_exact_rate": ratio(total["ocr_exact"], total["ocr_readable_truth"]),
        "ocr_abstention_rate": ratio(total["ocr_null"], total["ocr_readable_truth"]),
        "hallucination_rate": ratio(total["hallucinated_text"], total["unreadable_truth"]),
        "status_counts": {s: sum(1 for r in rows if r["status"] == s)
                          for s in ("complete", "partial", "review_required", "error")},
        **total,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("manifest")
    parser.add_argument("predictions")
    parser.add_argument("--iou", type=float, default=0.5)
    args = parser.parse_args(argv)
    manifest = {m["acquisition_id"]: m["truth"] for m in json.loads(Path(args.manifest).read_text("utf-8"))}
    rows = []
    for path in sorted(Path(args.predictions).glob("*.json")):
        result = PerceptionResult.model_validate_json(path.read_text("utf-8"))
        if result.acquisition_id in manifest:
            rows.append(score(result, manifest[result.acquisition_id], args.iou))
    print(json.dumps({"aggregate": aggregate(rows), "per_image": rows}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
