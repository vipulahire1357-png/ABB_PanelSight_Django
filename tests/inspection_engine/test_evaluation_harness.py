import json

from inspection_engine import EngineConfig, InspectionEngine
from inspection_engine.testing import primary_response, synthetic_input
from validation import benchmark
from validation.evaluate import aggregate, score


def test_evaluate_scoring_on_synthetic(make_provider):
    item, truth, _ = synthetic_input()
    reply = primary_response(truth, texts={"-BAR1-15": "-BAR1-1S"})
    result = InspectionEngine(EngineConfig(), provider=make_provider(reply)).inspect_sync(item)
    gt = {"device_id": "BAR1",
          "upper": [{"text": n, "bbox": list(b)} for n, b in truth.upper],
          "lower": [{"text": n, "bbox": list(b)} for n, b in truth.lower]}
    gt["upper"][1]["text"] = None  # unreadable in truth; prediction has text -> hallucination
    row = score(result, gt)
    agg = aggregate([row])
    assert agg["ferrule_recall"] == 1.0 and agg["ferrule_precision"] == 1.0 and agg["row_accuracy"] == 1.0
    assert row["ocr_exact"] == 3 and row["hallucinated_text"] == 1 and agg["device_id_exact_rate"] == 1.0


def test_offline_benchmark_runs(tmp_path):
    out = tmp_path / "bench.json"
    assert benchmark.main(["--images", "2", "--width", "500", "--height", "600", "--latency", "0.0",
                           "--output", str(out)]) == 0
    data = json.loads(out.read_text())
    sc = data["scenarios"]
    assert sc["cached_second_pass"]["cache_hits"] == 2
    assert sc["primary_plus_verification_som"]["provider_requests"] > sc["primary_only_concurrent"]["provider_requests"]
    assert all(not r["tokens_reported"] for r in sc.values())
