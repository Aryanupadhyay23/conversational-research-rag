"""Regression comparison gate for baseline vs candidate eval snapshots."""

import argparse
import json
import math
import sys

from backend.evals.metric_registry import rule_for

BASELINE_PATH = "baselines/baseline.json"
CANDIDATE_PATH = "baselines/candidate.json"
EXIT_CODE = {"PASS": 0, "FAIL": 1, "REVIEW": 2}


def load(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _is_number(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and not (isinstance(x, float) and math.isnan(x))


def classify(mid: str, bv, cv, rule: dict) -> dict:
    row = {"id": mid, "baseline": bv, "candidate": cv, "kind": rule["kind"], "direction": rule["direction"], "delta": None, "status": "info"}
    if bv is None:
        row["status"] = "new"
    elif cv is None:
        row["status"] = "dropped"
    elif rule["kind"] == "info":
        if _is_number(bv) and _is_number(cv):
            row["delta"] = cv - bv
    elif rule.get("bool") or isinstance(bv, bool) or isinstance(cv, bool):
        if bv == cv:
            row["status"] = "flat"
        elif not bv and cv:
            row["status"] = "improved"
        else:
            row["status"] = "blocked" if rule["kind"] == "gate" else "regressed"
    elif _is_number(bv) and _is_number(cv):
        delta = cv - bv
        row["delta"] = delta
        improved = (delta > 0) if rule["direction"] == "higher" else (delta < 0)
        if improved:
            row["status"] = "improved"
        elif abs(delta) <= max(rule["tol"], rule["rel_tol"] * abs(bv)):
            row["status"] = "flat"
        else:
            row["status"] = "blocked" if rule["kind"] == "gate" else "regressed"
    return row


def compare(baseline: dict, candidate: dict):
    b, c = baseline.get("metrics", {}), candidate.get("metrics", {})
    rows = [classify(mid, b.get(mid), c.get(mid), rule_for(mid)) for mid in sorted(set(b) | set(c))]
    if any(r["status"] == "blocked" for r in rows):
        return "FAIL", rows
    if any(r["status"] == "regressed" for r in rows):
        return "REVIEW", rows
    return "PASS", rows


def print_report(verdict: str, rows: list, show_all: bool = False) -> None:
    order = {"blocked": 0, "regressed": 1, "dropped": 2, "new": 3, "improved": 4, "flat": 5, "info": 6}
    shown = sorted((r for r in rows if show_all or r["kind"] != "info"), key=lambda r: (order.get(r["status"], 9), r["id"]))
    fmt = lambda v: str(v) if isinstance(v, bool) else ("nan" if isinstance(v, float) and math.isnan(v) else (f"{v:.4g}" if isinstance(v, float) else str(v)))

    print(f"{'=' * 90}\n{'metric':<44} {'baseline':>10} {'candidate':>10} {'delta':>10}  status\n{'-' * 90}")
    for r in shown:
        d = r["delta"]
        dstr = f"{d:+.4g}" if _is_number(d) else ""
        print(f"{r['id']:<44} {fmt(r['baseline']):>10} {fmt(r['candidate']):>10} {dstr:>10}  {r['status']}")
    print(f"{'=' * 90}\nVERDICT: {verdict}\n{'=' * 90}")


def main():
    ap = argparse.ArgumentParser(description="Compare two eval snapshots and return a verdict.")
    ap.add_argument("--baseline", default=BASELINE_PATH)
    ap.add_argument("--candidate", default=CANDIDATE_PATH)
    ap.add_argument("--all", action="store_true", help="also show info metrics")
    args = ap.parse_args()

    verdict, rows = compare(load(args.baseline), load(args.candidate))
    print_report(verdict, rows, show_all=args.all)
    sys.exit(EXIT_CODE[verdict])


if __name__ == "__main__":
    main()
