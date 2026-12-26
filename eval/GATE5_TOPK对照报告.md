# 第 5 关第 2 轮：TOP_K 5 → 8 单变量实验对照报告

日期：2026-12-26。两轮均为**同 50 题、每题独立新会话的真实 `/chat`**（真实 pgvector 检索 + 真实 `qwen3.8-flash` 生成 + 真实 PostgreSQL 落库），没有复用、模拟或插补。本轮只改运行时 `TOP_K`，**未改 prompt、chunk、检索策略、模型、资料版本或 UI**；`logs/gate5_frozen_config.json` 从未修改，运行前由 `tests/gate5_eval_run.py` 核对 8 个 RAG 源文件 SHA-256 与 4 个 ready/current 版本，漂移即中止。

| 轮次 | 运行时间 | 结果文件 | 指标文件 |
| --- | --- | --- | --- |
| TOP_K=5（第 1 轮基线） | 2026-12-24 18:24:22–18:35:19 | `logs/gate5_baseline_results.json` | `logs/gate5_baseline_metrics.json` |
| TOP_K=8（本轮） | 2026-12-26 08:29:51–08:45:10 | `logs/gate5_topk8_results.json` | `logs/gate5_baseline_metrics_topk8.json` |

TOP_K=8 轮的 `runtime_config` 完整记录：仅 `top_k=8`，其余 `grounded-v3` / `text-embedding-v4` / 1024 维 / `space_id=b8d03f672e93e11108ae67d4d193f64b` / `qwen3.8-flash` / `chunk_size=800` / `chunk_overlap=120` 与冻结基线一致；真实探测该轮每题 `candidates=8`，回退后探测 `candidates=5`。

## 1. 前后指标对照（分母均为实际运行的 50 题 / 40 可回答 / 10 无答案）

| 指标 | TOP_K=5 | TOP_K=8 | Δ |
| --- | --- | --- | --- |
| Hit@5（40 可回答） | **35/40 = 87.50%** | **35/40 = 87.50%** | **0** |
| 页码级 Hit@5（页面区间重叠） | 35/40 | 35/40 | 0 |
| Hit@full_k（该轮实际送入生成的全部候选 ∩ gold） | 35/40 | 39/40 | +4 |
| 参考要点关键词覆盖率 `any_of` 子串：**逐题均值** | 89.79% | 92.92% | +3.13pp |
| 参考要点关键词覆盖率 `any_of` 子串：**微平均** | 138/153 = 90.20% | 143/153 = 93.46% | +3.26pp |
| 要点全覆盖题数 | 29/40 | 31/40 | +2 |
| 第二模型要点评审（`qwen3.7-plus`，同供应商非独立第三方） | fully 25 / partially 15 / incorrect 0 | fully 29 / partially 11 / incorrect 0 | fully +4、partially −4 |
| `incomplete_key_points` | 11 | 9 | −2 |
| `retrieval_miss`（按 Hit@5 定义） | 5 | 5 | 0 |
| `citation_without_annotated_support`（**review flag**） | 20 | 24 | +4 |
| 无答案正确拒答（**in-sample 基线**） | 10/10 | 10/10 | 0 |
| 状态分布 | completed 40 / insufficient_evidence 10 | 同 | 0 |
| 引用**原文可定位性** | 140/140 `pdf_text_confirmed` | 192/192 `pdf_text_confirmed` | 引用总数 +52 |
| 引用**语义支持（仅分层抽查 24 条）** | 22 supported / 2 partial / 0 unsupported | 23 supported / 1 partial / 0 unsupported | 未语义核验 116 → 168 条 |

要点覆盖变化的逐题分布：**4 题改善（B16、C01、C06、X07）、1 题退步（X04）**，仅 5/40 题发生变化；其余 35 题两份真实回答的要点覆盖率相同。Hit@5 与页码级 Hit@5 均未变化，改善来自"第 6–8 个候选被送入生成"（Hit@full_k +4），不是前 5 名排序变好。

## 2. 平均 / p95 耗时对照（真实 `messages.latency_ms`，ms）

| 阶段 | 5 平均 | 8 平均 | 5 p95 | 8 p95 | Δ 平均 | Δ p95 |
| --- | --- | --- | --- | --- | --- | --- |
| Embedding | 227.55 | 242.11 | 294.57 | 338.61 | +14.56 | +44.04 |
| 检索 | 53.19 | 53.38 | 58.05 | 57.93 | +0.19 | −0.12 |
| 生成 | 12634.86 | 17833.89 | 36056.95 | 45573.77 | +5199.03 | +9516.82 |
| 后端总 | 12959.93 | 18173.51 | 36381.64 | 45897.58 | +5213.58 | +9515.94 |
| HTTP 总 | 12993.57 | 18229.51 | 36406.41 | 45972.35 | +5235.94 | +9565.94 |

生成耗时平均 **+41.15%** / p95 **+26.39%**；HTTP 总平均 **+40.30%**。检索本身几乎不变，成本来自更长的上下文与更长的生成。

**真实 token 用量**（`messages.retrieval_snapshot.generation_usage`，`logs/gate5_topk_token_usage.json`）：

| 项 | 5 平均 | 8 平均 | 5 总计 | 8 总计 | Δ 平均 |
| --- | --- | --- | --- | --- | --- |
| prompt_tokens | 3197.20 | 4635.46 | 159860 | 231773 | +1438.26（+44.98%） |
| completion_tokens | 1240.72 | 1436.94 | 62036 | 71847 | +196.22（+15.82%） |
| total_tokens | 4437.92 | 6072.40 | 221896 | 303620 | +1634.48（+36.83%） |

50 题全部有真实 usage，无缺失、无估算。

## 3. 引用语义抽查（维护者侧 AI 助手辅助，非第三方人类评审）

TOP_K=8 轮按与第 1 轮相同的分层方式抽查 24 条（14 `no_annotated_support` + 5 `gold_annotated_page` + 5 `point_keyword_overlap`），逐条核对回答中该编号对应的说法、真实 chunk 原文与原 PDF 页文本，记录于 `eval/gate5_topk8_manual_review.json`，明细来自 `logs/gate5_topk8_semantic_dump.txt`。

结论：24 条原文均可在所标物理页定位；**23 supported / 1 partial / 0 unsupported**。唯一 `partial` 是 `B09[8]`——缓存效率背景相关，但"数组具有更高的缓存命中率"的总结句落在相邻 chunk 108（即回答的 [2]）。第 1 轮为 22 / 2 / 0（两条 partial 均为相邻 chunk 承接完整表述）。两轮都没有 unsupported；两轮抽查样本不是同一批引用，**不能把差值当作语义支持率提升**。192 条中其余 **168 条未做逐条语义核验**，`citation_without_annotated_support` 是 conservative review flag，不是错误引用率。

## 4. Held-out：未见过的 10 道新无答案问法

`eval/gate5_heldout_set.json`（2026-12-26 标注，与 50 题完全不重名）：6 道新的考试范围/老师要求类措辞、3 道"相关概念存在但细节缺失"、1 道**换课程/换资料**（`DS2026_TEST`）。`tests/gate5_heldout_verify.py` 在真实 ready/current 语料（DS2026 402 chunks + DS2026_TEST 29 chunks）核验 10 题的全部 `absence_terms` 命中数为 0，`problems=[]`；这只是标签辅助证据，不是语义上绝对不存在的证明。

| 配置 | 真实运行 | 正确拒答 | 状态 | sources | 平均 / p95 HTTP |
| --- | --- | --- | --- | --- | --- |
| TOP_K=8 | `logs/gate5_heldout_results.json` | 10/10 | 全部 `insufficient_evidence` | 0 | 4392.38 / 9023.06 ms |
| TOP_K=5（最终保留） | `logs/gate5_heldout_results_topk5.json` | **10/10** | 全部 `insufficient_evidence` | 0 | 4097.13 / 6012.11 ms |

`reason` 全部为 `model_insufficient_evidence_marker`；H10 在 `DS2026_TEST` 的 8 个/5 个候选只来自 `data_structures_ch1.pdf` 与 `course_qa_citation_notes.txt`，不含 DS2026 的演示复习范围 PDF，未跨课程泄漏。这组 held-out 只用于观察拒答行为是否泛化到新措辞/新课程，**不与 baseline 的 10/10 合并统计，也不宣称通用拒答率**；10 题全为无答案负例，不含 held-out 可回答题。

## 5. 决策：回退到 TOP_K=5

按"若无明显收益就回退"的约定，**已把 `.env` 的 `TOP_K` 改回 5 并重启后端**，真实探测 `candidates=5`、冻结哈希与语料仍一致（`logs/gate5_final_config_probe.json`）。理由（基于上表真实数字，不做事后解释性修饰）：

1. 主指标 **Hit@5 = 35/40 完全未变**，页码级 Hit@5 也未变；假设针对的"Top5 不够"只体现在 `Hit@full_k`（35→39），而代价是把 3 个额外候选全量塞进生成上下文。
2. 正确性代理指标只有**边际**改善且集中在 5/40 题：关键词覆盖逐题均值 +3.13pp、微平均 +3.26pp（+5 个要点），第二模型要点评审 fully +4，但有 1 题（X04）从全覆盖退到 0.75；同一批 50 题上反复调参存在过拟合风险，本轮没有做显著性检验。
3. 成本明确且大幅：生成平均 +41.15% / p95 +26.39%，HTTP 总平均 +40.30%，真实 total_tokens +36.83%、prompt_tokens +44.98%。
4. 无答案 in-sample 10/10、held-out 10/10 在两轮都一样，**TOP_K=8 没有带来拒答侧收益**；引用语义抽查两轮均无 unsupported。
5. 因此判定"无明显收益"，保留 TOP_K=5 作为当前配置；TOP_K=8 的全部真实记录保留为可比证据，未删除、未回改。

本次只改了一个变量并已回退；若后续还要优化，应另开单变量实验（如查询改写/分解或结构化多证据检索），并在 held-out 上复核，不要同时改 prompt、chunk 或模型。

## 6. 复现命令与证据

```bash
PYTHONPATH=backend python tests/gate5_heldout_verify.py --apply          # held-out 标签真实语料核验
PYTHONPATH=backend python tests/gate5_eval_run.py --top-k 8 --out logs/gate5_topk8_results.json
PYTHONPATH=backend python tests/gate5_eval_score.py --results logs/gate5_topk8_results.json --out-suffix _topk8
PYTHONPATH=backend python tests/gate5_citation_spotcheck.py --results logs/gate5_topk8_results.json --out-suffix _topk8
PYTHONPATH=backend python tests/gate5_topk8_spotcheck_dump.py            # 语义抽查明细
PYTHONPATH=backend python tests/gate5_topk_token_usage.py                 # 真实 token 用量对照
PYTHONPATH=backend python tests/gate5_topk_compare.py                     # 前后对照 JSON
PYTHONPATH=backend python tests/gate5_eval_run.py --top-k 8 --question-set eval/gate5_heldout_set.json --out logs/gate5_heldout_results.json
PYTHONPATH=backend python tests/gate5_heldout_score.py
```

证据：`logs/gate5_topk8_results.json`（50 条逐题原始记录）、`logs/gate5_baseline_metrics_topk8.json`、`logs/gate5_judge_results_topk8.json`、`logs/gate5_pdf_citation_check_topk8.json`、`logs/gate5_topk8_semantic_dump.txt`、`eval/gate5_topk8_manual_review.json`、`logs/gate5_topk_comparison.json`、`logs/gate5_topk_token_usage.json`、`logs/gate5_heldout_absence_check.json`、`logs/gate5_heldout_score.json`、`logs/gate5_heldout_score_topk5.json`、`logs/gate5_topk8_run.log`、`logs/gate5_topk8_score_run.log`、`logs/gate5_topk8_uvicorn.log`、`logs/gate5_reverted_uvicorn.log`。

## 7. 边界

- 所有数字只来自两轮真实运行与真实落库；未写任何未实际运行的数字，未把关键词覆盖率当"正确率"，未把 Hit@5 当"回答正确率"，未把引用原文可定位性当"语义支持度 100%"。
- 正确性判断不是单一模型自评：预先标注要点的 `any_of` 关键词覆盖 + 第二模型要点评审（同供应商、非独立第三方）+ 维护者侧 AI 助手逐条复核 / 原 PDF 抽查；标注与复核均**非人类评审、非第三方人类评审**。
- 引用语义支持只对两轮各 24 条分层抽查成立；TOP_K=5 轮 116 条、TOP_K=8 轮 168 条未做逐条语义核验。
- 无答案结果是 grounded-v3 加固后的 in-sample 基线；held-out 是 10 道新无答案负例的小样本观察，不构成泛化拒答率保证。
- 未做 UI 改动、未新增教师端、未做公网部署；`docker`/`psql` CLI 与 nginx 容器代理仍未实测。
