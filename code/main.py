"""CLI entry point for the HackerRank Orchestrate December 2026 Marketing Agent."""

from __future__ import annotations

import argparse
import csv
import json
import logging
import sys
import time
from pathlib import Path
from typing import Any

# Ensure code/ is on sys.path when invoked from repository root or code/
CODE_DIR = Path(__file__).resolve().parent
REPO_ROOT = CODE_DIR.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from agent.creative_analyzer import CreativeAnalyzer
from agent.data_loader import DatasetRepository
from agent.llm_client import OptionalGeminiClient
from agent.planner import CampaignPlanner
from agent.validator import REQUIRED_COLUMNS, validate_output_csv

logger = logging.getLogger("marketing_agent")


def write_usage_report(
    report_path: Path,
    requests_count: int,
    elapsed_sec: float,
    llm_stats: dict[str, Any],
) -> None:
    report_path.parent.mkdir(parents=True, exist_ok=True)
    provider = llm_stats.get("provider", "None (Deterministic Engine + Verified Media Catalog)")
    model_name = llm_stats.get("model", "deterministic-python-v1")
    calls = llm_stats.get("calls", 0)
    in_tok = llm_stats.get("input_tokens", 0)
    out_tok = llm_stats.get("output_tokens", 0)
    tot_tok = in_tok + out_tok
    tot_cost = llm_stats.get("estimated_cost_usd", 0.0)
    avg_tok = (tot_tok / requests_count) if requests_count else 0.0
    avg_cost = (tot_cost / requests_count) if requests_count else 0.0

    content = f"""# Token Usage and Cost Report

## Final Full-Dataset Run Summary

- **Requests Processed**: {requests_count}
- **Execution Mode**: {"Hybrid LLM + Deterministic Verification" if calls > 0 else "Deterministic Python Analytics, Constraint Optimization & Verified Media Catalog (No External LLM API Calls)"}
- **Runtime**: {elapsed_sec:.2f} seconds
- **Model Provider**: {provider}
- **Model Name**: {model_name}
- **Number of Model Calls**: {calls}
- **Input Tokens**: {in_tok}
- **Output Tokens**: {out_tok}
- **Total Tokens**: {tot_tok}
- **Estimated Total Cost (USD)**: ${tot_cost:.6f}
- **Average Tokens per Request**: {avg_tok:.2f}
- **Estimated Cost per Request (USD)**: ${avg_cost:.6f}

## Notes on Model Accounting

- All arithmetic calculations, `as_of` cutoff filtering, SQLite joins, secondary metric rate checks, full-block projections, signed contribution formulas, and budget constraint optimizations are executed deterministically in Python (`agent/`).
- No external LLM API key was configured in the runtime environment (`GEMINI_API_KEY` unset), so **0 external API calls and 0 model API tokens** were incurred during the production run that generated `output.csv`.
- Creative visual inspection used local image/video inspection documented in `prompts/media_catalog.json` alongside deterministic copy/CTA/video-segment matching in `agent/creative_analyzer.py`.
"""
    report_path.write_text(content, encoding="utf-8", newline="\n")


def run_pipeline(
    dataset_dir: Path,
    requests_csv: str,
    output_csv: Path,
    traces_path: Path,
    usage_report_path: Path | None = None,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    repo = DatasetRepository(dataset_dir)
    catalog_path = CODE_DIR / "prompts" / "media_catalog.json"
    llm_client = OptionalGeminiClient()
    analyzer = CreativeAnalyzer(dataset_dir, catalog_path, llm_client=llm_client)
    planner = CampaignPlanner(repo, analyzer)

    requests = repo.load_requests(requests_csv)
    logger.info("Loaded %d requests from %s", len(requests), requests_csv)
    rows: list[dict[str, Any]] = []
    traces: list[dict[str, Any]] = []
    failed_cases: list[str] = []

    for req in requests:
        try:
            row, trace = planner.plan_case(req)
            rows.append(row)
            traces.append(trace)
        except Exception as exc:
            logger.exception("Failed planning %s: %s", req.case_id, exc)
            failed_cases.append(req.case_id)
            raise

    output_csv.parent.mkdir(parents=True, exist_ok=True)
    with open(output_csv, "w", encoding="utf-8", newline="\n") as f:
        writer = csv.DictWriter(f, fieldnames=REQUIRED_COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)

    traces_path.parent.mkdir(parents=True, exist_ok=True)
    with open(traces_path, "w", encoding="utf-8", newline="\n") as f:
        for tr in traces:
            f.write(json.dumps(tr, ensure_ascii=False, separators=(",", ":")) + "\n")

    elapsed = time.perf_counter() - t0
    validation = validate_output_csv(output_csv, repo, requests_csv=requests_csv)
    llm_stats = llm_client.tracker.to_dict()

    if usage_report_path is not None:
        write_usage_report(usage_report_path, len(requests), elapsed, llm_stats)

    return {
        "requests_count": len(requests),
        "failed_count": len(failed_cases),
        "elapsed_sec": round(elapsed, 3),
        "output_csv": str(output_csv),
        "traces_path": str(traces_path),
        "llm_usage": llm_stats,
        "validation": validation,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Marketing Campaign Optimization Agent")
    parser.add_argument("--dataset", type=Path, default=REPO_ROOT / "dataset")
    parser.add_argument("--requests", type=str, default="marketing_requests.csv")
    parser.add_argument("--output", type=Path, default=REPO_ROOT / "output.csv")
    parser.add_argument("--samples", action="store_true", help="Run on 37 sample requests instead of scored requests")
    args = parser.parse_args()

    if args.samples:
        requests_csv = "sample_marketing_requests.csv"
        out_path = CODE_DIR / "evaluation" / "sample_run_output.csv"
        traces_path = CODE_DIR / "evaluation" / "traces" / "sample_traces.jsonl"
        usage_path = None
    else:
        requests_csv = args.requests
        out_path = args.output
        traces_path = CODE_DIR / "evaluation" / "traces" / "scored_traces.jsonl"
        usage_path = CODE_DIR / "evaluation" / "usage_report.md"

    summary = run_pipeline(
        dataset_dir=args.dataset,
        requests_csv=requests_csv,
        output_csv=out_path,
        traces_path=traces_path,
        usage_report_path=usage_path,
    )
    print(json.dumps(summary, indent=2))
    return 0 if summary["validation"]["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
