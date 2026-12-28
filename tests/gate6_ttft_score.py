"""Gate 6 TTFT experiment: distribution comparison + quality checks.

Reads logs/gate6_ttft_raw_results.json (24 real /chat/stream runs), the
pre-registered 12-question sample and the Gate5 scoring helpers (same any_of
keyword coverage and same second-model point review). Never invents a result:
the script aborts if the run is incomplete or the judge calls fail.

Outputs: logs/gate6_ttft_comparison.json
         logs/gate6_ttft_judge_results.json
         logs/gate6_ttft_report.md
"""
from __future__ import annotations

import json
import re
import statistics
import sys
from collections import Counter
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "tests"))
from app.config import Settings  # noqa: E402
from app.dotenv import load_dotenv  # noqa: E402
from app.providers.generation import OpenAICompatibleChatProvider  # noqa: E402
from gate5_eval_score import FIXED_INSUFFICIENT, JUDGE_MODEL, judge, point_hits  # noqa: E402

load_dotenv()
SETTINGS = Settings.from_env()
RAW = ROOT / "logs" / "gate6_ttft_raw_results.json"
PRE = ROOT / "eval" / "gate6_ttft_preregistration.json"
OUT = ROOT / "logs" / "gate6_ttft_comparison.json"
JUDGE_OUT = ROOT / "logs" / "gate6_ttft_judge_results.json"
REPORT = ROOT / "logs" / "gate6_ttft_report.md"


def stats(values: list[float]) -> dict:
    v = sorted(values)
    if not v:
        return {"n": 0}
    return {"n": len(v), "mean": round(statistics.mean(v), 2),
            "median": round(statistics.median(v), 2),
            "p95": round(v[max(0, min(len(v) - 1, int(0.95 * len(v))))], 2),
            "min": round(v[0], 2), "max": round(v[-1], 2),
            "values": [round(x, 2) for x in v],
            "p95_note": "与第 5 关一致：sorted[int(0.95*n)]；n=10 时 p95==最大值，样本小须看全分布"}


def marker_indices(answer: str) -> list[int]:
    return [int(m) for m in re.findall(r"\[(\d+)\]", answer or "")]


def quality(rec: dict, judge_result: dict | None) -> dict:
    points = next(q["reference_points"] for q in PRE_Q["questions"] if q["id"] == rec["id"])
    hits = point_hits(rec.get("answer") or "", points)
    coverage = sum(1 for h in hits if h["hit"]) / len(hits) if hits else None
    src_ids = [s.get("id") for s in rec.get("sources") or []]
    markers = marker_indices(rec.get("answer") or "")
    labels = []
    if rec.get("http_status") != 200 or rec.get("transport_error"):
        labels.append("generation_error")
    if rec.get("marker_in_deltas"):
        labels.append("marker_flashed")
    if rec.get("answerable"):
        if rec.get("status") != "completed":
            labels.append("answer_false_refusal")
        if any(m not in src_ids for m in markers):
            labels.append("citation_marker_without_source")
    else:
        refusal_ok = (rec.get("status") == "insufficient_evidence"
                      and rec.get("answer") == FIXED_INSUFFICIENT
                      and not rec.get("sources"))
        if not refusal_ok:
            labels.append("false_answer_on_no_answer_question")
    return {"id": rec["id"], "arm": rec["arm"], "answerable": rec["answerable"],
            "status": rec.get("status"), "sources_count": len(rec.get("sources") or []),
            "answer_markers": markers, "source_ids": src_ids,
            "citation_marker_without_source": any(m not in src_ids for m in markers),
            "refusal_ok": (rec.get("status") == "insufficient_evidence"
                           and rec.get("answer") == FIXED_INSUFFICIENT
                           and not rec.get("sources")) if not rec["answerable"] else None,
            "point_hits": hits, "point_coverage": coverage,
            "second_model_verdict": (judge_result or {}).get("verdict"),
            "error_labels": labels or ["clean"]}


def main() -> None:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--reuse-judge", default="", help="reuse existing judge results JSON")
    args = ap.parse_args()
    global PRE_Q
    PRE_Q = json.loads(PRE.read_text(encoding="utf-8"))
    doc = json.loads(RAW.read_text(encoding="utf-8"))
    assert doc["complete"] and doc["records_count"] == 24, "A/B run incomplete; refuse to score"
    recs = doc["records"]
    by_arm = {a: [r for r in recs if r["arm"] == a] for a in ("A", "B")}
    for a in ("A", "B"):
        assert len(by_arm[a]) == 12 and [r["id"] for r in by_arm[a]] == \
            [q["id"] for q in PRE_Q["questions"]], f"arm {a} sample mismatch"

    # Second-model point review (same vendor, not an independent third party).
    if args.reuse_judge:
        judge_doc = json.loads((ROOT / args.reuse_judge).read_text(encoding="utf-8"))
        judge_results = judge_doc["results"]
    else:
        judge_settings = replace(SETTINGS, generation_model=JUDGE_MODEL,
                                 generation_model_version=JUDGE_MODEL)
        provider = OpenAICompatibleChatProvider(judge_settings)
        judge_results = {}
        for r in recs:
            if not r["answerable"]:
                continue
            annotated = dict(r, reference_points=next(
                q["reference_points"] for q in PRE_Q["questions"] if q["id"] == r["id"]))
            j = judge(annotated, provider)
            judge_results[f'{r["arm"]}:{r["id"]}'] = j
            print("JUDGE", r["arm"], r["id"], j.get("verdict"),
                  (j.get("error") or "")[:80], flush=True)
        judge_doc = {"judge_model": JUDGE_MODEL,
                     "generation_model_under_test": SETTINGS.generation_model,
                     "note": "第二模型要点评审（同供应商，非独立第三方）；只表示参考要点覆盖，不检查引用语义、不做事实审计；只评审 10 道可回答题",
                     "results": judge_results}
        JUDGE_OUT.write_text(json.dumps(judge_doc, ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8")
    assert len(judge_results) == 20, "judge results incomplete"
    assert all(j.get("ok") for j in judge_results.values()), "judge call failed; no invented verdict"

    arms = {}
    for a in ("A", "B"):
        rs = by_arm[a]
        answerable = [r for r in rs if r["answerable"]]
        # Primary distributions: the 10 answerable questions. The 2 no-answer
        # questions have NO visible delta by design, hence no TTFT to measure.
        ttft = [r["ttft_ms"] for r in answerable if r.get("ttft_ms") is not None]
        total = [r["total_ms"] for r in answerable]
        total_all = [r["total_ms"] for r in rs]
        qs = [quality(r, judge_results.get(f'{a}:{r["id"]}')) for r in rs]
        cov = [q["point_coverage"] for q in qs if q["answerable"]]
        point_hits_flat = [h for q in qs if q["answerable"] for h in q["point_hits"]]
        verdicts = Counter((judge_results[f'{a}:{q["id"]}'].get("verdict")
                            for q in qs if q["answerable"]))
        labels = Counter(l for q in qs for l in q["error_labels"])
        arms[a] = {
            "arm_name": PRE_Q["arms"][a]["name"], "n": len(rs),
            "ttft_ms_primary_10_answerable": stats(ttft),
            "total_ms_primary_10_answerable": stats(total),
            "total_ms_all_12": stats(total_all),
            "server_ttft_ms": stats([r["server_ttft_ms"] for r in answerable
                                     if r.get("server_ttft_ms") is not None]),
            "tokens": {
                "prompt_tokens": stats([r["tokens"]["prompt_tokens"] for r in rs
                                        if r["tokens"]["prompt_tokens"] is not None]),
                "completion_tokens": stats([r["tokens"]["completion_tokens"] for r in rs
                                            if r["tokens"]["completion_tokens"] is not None]),
                "reasoning_tokens": stats([r["tokens"]["reasoning_tokens"] for r in rs
                                           if r["tokens"]["reasoning_tokens"] is not None]),
                "reasoning_tokens_field_present": sum(
                    1 for r in rs if r["tokens"]["reasoning_tokens_field_present"]),
                "note": "reasoning_tokens 来自供应商 usage.completion_tokens_details；B 臂不返回该字段（记为无独立推理 token）",
            },
            "quality": {
                "per_question": qs,
                "keyword_coverage_macro": round(statistics.mean(cov), 4),
                "keyword_coverage_micro": round(
                    sum(1 for h in point_hits_flat if h["hit"]) / len(point_hits_flat), 4),
                "keyword_coverage_note": "same any_of 自动子串指标，非正确率",
                "second_model_verdicts": dict(verdicts),
                "no_answer_refusal_ok": sum(1 for q in qs if q["refusal_ok"] is True),
                "error_labels": dict(labels),
            },
        }

    A, B = arms["A"], arms["B"]
    med_a, med_b = A["ttft_ms_primary_10_answerable"]["median"], B["ttft_ms_primary_10_answerable"]["median"]
    tot_a, tot_b = A["total_ms_primary_10_answerable"]["median"], B["total_ms_primary_10_answerable"]["median"]
    ttft_red = round((med_a - med_b) / med_a, 4)
    total_red = round((tot_a - tot_b) / tot_a, 4)
    gate = PRE_Q["preregistered_decision"]
    quality_ok = {
        "no_new_errors": all(not any(l in q["error_labels"] for l in
                                     ("generation_error", "answer_false_refusal",
                                      "false_answer_on_no_answer_question",
                                      "citation_marker_without_source", "marker_flashed"))
                             for a in ("A", "B") for q in arms[a]["quality"]["per_question"]),
        "coverage_drop_le_005": B["quality"]["keyword_coverage_macro"] >=
                                A["quality"]["keyword_coverage_macro"] - 0.05,
        "second_model_not_worse": (
            B["quality"]["second_model_verdicts"].get("fully_correct", 0) >=
            A["quality"]["second_model_verdicts"].get("fully_correct", 0)
            and B["quality"]["second_model_verdicts"].get("incorrect", 0) <=
            A["quality"]["second_model_verdicts"].get("incorrect", 0)),
        "refusals_ok_in_b": B["quality"]["no_answer_refusal_ok"] == 2,
    }
    passed = (ttft_red >= gate["ttft_median_reduction_at_least"]
              and total_red >= gate["total_median_reduction_at_least"]
              and all(quality_ok.values()))
    comparison = {
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "experiment": "Gate 6 TTFT 单变量（enable_thinking=false）",
        "raw_evidence": "logs/gate6_ttft_raw_results.json",
        "judge_evidence": "logs/gate6_ttft_judge_results.json",
        "preregistration": str(PRE.relative_to(ROOT)),
        "capability": "logs/gate6_ttft_capability.json",
        "primary_distribution_scope": "10 道可回答题；2 道无答案题按设计无可见 delta，因此无 TTFT；总耗时另给 12 题全量口径",
        "arms": arms,
        "comparison": {"ttft_median_A_ms": med_a, "ttft_median_B_ms": med_b,
                       "ttft_median_reduction": ttft_red,
                       "ttft_p95_A_ms": A["ttft_ms_primary_10_answerable"]["p95"],
                       "ttft_p95_B_ms": B["ttft_ms_primary_10_answerable"]["p95"],
                       "total_median_A_ms": tot_a, "total_median_B_ms": tot_b,
                       "total_median_reduction": total_red,
                       "keyword_coverage_macro_A": A["quality"]["keyword_coverage_macro"],
                       "keyword_coverage_macro_B": B["quality"]["keyword_coverage_macro"]},
        "preregistered_gate": {"ttft_median_at_least": gate["ttft_median_reduction_at_least"],
                               "total_median_at_least": gate["total_median_reduction_at_least"],
                               "quality_checks": quality_ok, "passed": passed},
        "decision": ("达到预注册标准，但仅提交证据复审；不做完整 50 题确认、不改 .env、不进入批次 B"
                     if passed else
                     "未达标或质量退化：回退保持 thinking-on，如实保留负结果"),
        "caveats": ["12 题小样本，p95 在 n=10 时等于最大值；必须看全分布",
                    "第二模型要点评审 qwen3.7-plus 同供应商、非独立第三方",
                    "参考要点关键词覆盖是 same any_of 子串指标，不是正确率",
                    "不记录也不展示内部思维链，只记录 reasoning_tokens 计数",
                    "前一轮 13.36s 与 4.75s 波动很大，本轮以 12 题分布判断，不以单次结果下结论"],
    }
    OUT.write_text(json.dumps(comparison, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    lines = ["# 第 6 关 TTFT 单变量实验结果（真实 /chat/stream）", "",
             f"- 生成时间：{comparison['generated_at']}",
             f"- 两臂：A={A['arm_name']}（当前 payload），B={B['arm_name']}（仅 enable_thinking=false）",
             f"- 样本：预注册 12 题（10 可回答 + 2 无答案），每题独立新会话，A/B 交错",
             f"- 主口径：{comparison['primary_distribution_scope']}", "",
             "## 延迟分布（10 道可回答题）", "",
             "| 指标 | A thinking-on | B thinking-off | 变化 |", "| --- | --- | --- | --- |",
             f"| TTFT 中位数 ms | {med_a} | {med_b} | -{ttft_red*100:.1f}% |",
             f"| TTFT p95 ms | {A['ttft_ms_primary_10_answerable']['p95']} | {B['ttft_ms_primary_10_answerable']['p95']} | - |",
             f"| TTFT 均值 ms | {A['ttft_ms_primary_10_answerable']['mean']} | {B['ttft_ms_primary_10_answerable']['mean']} | - |",
             f"| 总耗时中位数 ms | {tot_a} | {tot_b} | -{total_red*100:.1f}% |",
             f"| 总耗时 p95 ms | {A['total_ms_primary_10_answerable']['p95']} | {B['total_ms_primary_10_answerable']['p95']} | - |",
             "", f"- A TTFT 全分布：{A['ttft_ms_primary_10_answerable']['values']}",
             f"- B TTFT 全分布：{B['ttft_ms_primary_10_answerable']['values']}", "",
             "## tokens（12 题）", "",
             f"- A reasoning_tokens 中位数 {A['tokens']['reasoning_tokens'].get('median')}，字段出现 {A['tokens']['reasoning_tokens_field_present']}/12",
             f"- B reasoning_tokens 字段出现 {B['tokens']['reasoning_tokens_field_present']}/12", "",
             "## 质量", "",
             "| 指标 | A | B |", "| --- | --- | --- |",
             f"| 参考要点关键词覆盖逐题均值 | {A['quality']['keyword_coverage_macro']} | {B['quality']['keyword_coverage_macro']} |",
             f"| 第二模型要点评审 | {A['quality']['second_model_verdicts']} | {B['quality']['second_model_verdicts']} |",
             f"| 无答案正确拒答 | {A['quality']['no_answer_refusal_ok']}/2 | {B['quality']['no_answer_refusal_ok']}/2 |",
             f"| 错误标签 | {A['quality']['error_labels']} | {B['quality']['error_labels']} |", "",
             "## 预注册判定", "",
             f"- TTFT 中位数降幅 {ttft_red*100:.1f}%（门槛 ≥{gate['ttft_median_reduction_at_least']*100:.0f}%）",
             f"- 总耗时中位数降幅 {total_red*100:.1f}%（门槛 ≥{gate['total_median_reduction_at_least']*100:.0f}%，为「明显下降」的预注册量化解释）",
             f"- 质量检查：{quality_ok}", f"- 结论：**{'达标' if passed else '未达标'}** — {comparison['decision']}", "",
             "## 边界", ""] + [f"- {c}" for c in comparison["caveats"]]
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({"comparison": comparison["comparison"],
                      "gate": comparison["preregistered_gate"],
                      "decision": comparison["decision"]}, ensure_ascii=False, indent=2))
    print("GATE6_TTFT_SCORE ->", OUT, REPORT)


if __name__ == "__main__":
    main()
