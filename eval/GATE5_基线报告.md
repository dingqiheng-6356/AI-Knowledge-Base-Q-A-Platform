# 第 5 关：50 题标注集与第一轮基线真实结果

日期：2026-12-24（报告口径于 2026-12-26 按《GATE5_评审意见.md》修订，见 §8；**数字未改，只改定义与表述**）。所有数字均来自本轮真实运行的 50 次 `/chat`（真实 pgvector 检索 + 真实 `qwen3.8-flash` 生成 + 真实 PostgreSQL 落库），没有补测、插补、模拟或沿用第 4 关的 A/B 结果。**本轮未改任何检索 / prompt / chunk / top_k / 模型 / 资料版本配置**。

## 1. 前置修复：chunk 冗余列一致性

- `backend/app/cli.py` 的 `cmd_move_document` 现在在**同一事务**里 `UPDATE documents.course_id` 后调用 `sync_chunk_course_ids()`，由 `chunks → document_versions → documents` 父链重算 `chunks.course_id`，随后用 `chunk_course_mismatches()` 断言全库 0 不一致行，否则回滚。
- 新增维护者命令 `sync-chunk-course` 用于存量修复；真实库一次修正 29 行（`data_structures_ch1` 27、`course_qa_citation_notes` 2），修后 433 个 chunk 全库 0 不一致。
- 检索 SQL 仍是 `WHERE d.course_id = :course_id` 的父链过滤，未回退到冗余列；真实 embedding + 真实 pgvector 探测确认 DS2026 Top5 不含测试课程 chunk；159→189 条历史 `message_sources` 引用全部可通过父链读回。
- 证据：`logs/gate5_chunk_sync.log`、`logs/gate5_chunk_consistency.log`、`logs/gate5_chunk_consistency_evidence.json`（12 项断言全过，含事务内回滚的移动模拟）、`logs/gate5_regressions.log`（unittest 122 OK、pytest 122 passed+39 subtests、gate4 after 51/36、HTTP E2E 113/60）。

## 2. 冻结配置（`logs/gate5_frozen_config.json`）

| 项 | 冻结值 |
| --- | --- |
| PROMPT_VERSION | `grounded-v3` |
| TOP_K | 5（精确余弦 `<=>`，父链 + `is_current AND status='ready'` + 版本/片段双 `embedding_space_id` 过滤） |
| Embedding | `text-embedding-v4`，1024 维，`space_id=b8d03f672e93e11108ae67d4d193f64b` |
| 生成模型 | `qwen3.8-flash`（`GENERATION_MAX_TOKENS=800`、`TEMPERATURE=0`、`MAX_RETRIES=2`） |
| Chunk 配置 | `CHUNKER_VERSION` 冻结、`chunk_size=800`、`chunk_overlap=120` |
| 资料版本 | DS2026：`data_structures_hello_algo.pdf` v1（399 chunks，sha `7a1bb221…`）、`数据结构期末复习范围_演示用.pdf` v2（3 chunks，sha `f0c79784…`）；DS2026_TEST：`data_structures_ch1.pdf` v1、`course_qa_citation_notes.txt` v1 |
| 其他 | `alembic_version=0002_import_idempotency_key`、全库 433 chunks 均为 1024 维、8 个 RAG 源文件 SHA-256 留痕 |

评估运行脚本 `tests/gate5_eval_run.py` 每次先核对源文件哈希与语料版本，不一致即中止，保证基线可比。

## 3. 标注集（`eval/gate5_question_set.json`）

| 类型 | 题数 |
| --- | --- |
| 基础概念 | 20（B01–B20） |
| 概念比较 | 10（C01–C10） |
| 跨章节/跨文档 | 10（X01–X10） |
| 资料中无答案 | 10（N01–N10）：考试范围/老师要求类 5，相关概念存在但细节缺失 5 |
| 合计 | **50**（可回答 40 / 无答案 10） |

每题标注：类型、可回答/无答案、问题、`gold_evidence`（原 PDF 文件名 + 物理页码 + 原文短语）、`reference_points`（要点文本 + 等价说法 `any_of`）、标注日期/辅助标注者/原文出处。无答案题额外标注子类、特征词 `absence_terms` 与期望拒答三条件。

- 标注先于系统运行完成，来源是原 PDF 文本与真实 chunk，**没有用系统回答反推标准答案**。
- 标注由 **WorkBuddy（维护者侧 AI 助手）辅助标注，非人类评审、非第三方人类评审**；原 PDF 文本比对与真实 chunk 逐条核对由该助手执行。
- `tests/gate5_resolve_gold.py` 在真实库把 63 个不重复 gold chunk 解析出来并核验页码/文件名；10 道无答案题的特征词在 402 个冻结语料 chunk 中命中数均为 0。这只作为无答案标签的**辅助证据**，不是语义上绝对不存在的形式化证明。
- 证据：`logs/gate5_gold_resolution.json`（50 题、40/10、子类 5/5、problems=[]）。
- 标注页可能是跨页 chunk 的 `page_end`（如 B01 标注页 20，chunk 27 为 19–20），页码级判定按 chunk 的 `page_start–page_end` 区间重叠计算。

## 4. 第一轮基线真实结果（`logs/gate5_baseline_metrics.json`）

| 指标 | 结果 | 分母/定义 |
| --- | --- | --- |
| Hit@5 | **35/40 = 87.50%** | 40 道可回答问题；Top5 `chunk_id` 与标注 `gold_chunk_ids` 有交集 |
| 页码级 Hit@5（辅助口径） | 35/40 = 87.50% | 文件名相同且 `page_start <= 标注页 <= page_end` 的**页面区间重叠**判断 |
| **参考要点关键词覆盖率**（`any_of` 子串匹配） | **逐题均值 89.79%**；**微平均 138/153 = 90.20%**；29/40 题要点全覆盖（72.50%） | 40 题共 153 条预先标注的参考要点，命中任一等价说法即覆盖；**两个百分比口径不同、分开列出**；这是自动关键词命中，不是人工评分，也不是开放式正确率 |
| 第二模型要点评审（同供应商，非独立第三方） | `qwen3.7-plus` 40 次调用全部成功；fully_correct 25 / partially_correct 15 / incorrect 0 | 只表示对 40 条回答的**参考要点覆盖判断**；与被测 `qwen3.8-flash` 不同但同属阿里云百炼 API，可能共享偏差；未检查引用语义、未做事实审计，不能写成"40/40 完全正确" |
| 无答案正确拒答（**in-sample 基线**） | **10/10 = 100%** | `insufficient_evidence` + 固定文案 + `sources=[]` 三者同时满足；其中 5 道正是 grounded-v3 重点加固的考试范围/老师要求题型，**不宣称泛化拒答率** |
| **引用原文可定位性** | **140/140** `pdf_text_confirmed` | 逐条用 PyMuPDF 对照所标 PDF 物理页文本、按 12 字 shingle 重叠确认；证明的是**来源可定位 / 文本一致**，不是语义支持 |
| 引用自动分层 | 标注原页 50 / 要点关键词重叠 54 / 两者都无 36 | 自动 review flag 分层，不判定对错 |
| **引用语义支持度（分层抽查 24 条）** | **22 supported / 2 partial / 0 unsupported** | 见 `eval/gate5_manual_review.json`；由维护者侧 AI 助手逐条阅读回答、chunk 原文与原 PDF 页文本完成，**非第三方人类评审** |
| 未逐条语义核验 | **116 条** | 140 − 24；仅由原 PDF 文本比对 + 要点关键词覆盖覆盖，未做逐条语义判断 |
| 状态分布 | completed 40、insufficient_evidence 10、error 0 | 50 次真实 `/chat`，每题独立新会话 |

耗时（真实 `messages.latency_ms`，单位 ms）：

| 阶段 | n | 平均 | 中位 | p95 | 最大 |
| --- | --- | --- | --- | --- | --- |
| Embedding | 50 | 227.55 | 223.41 | 294.57 | 321.15 |
| 检索 | 50 | 53.19 | 52.95 | 58.05 | 59.38 |
| 生成 | 50 | 12634.86 | 9090.56 | 36056.95 | 37965.31 |
| 后端总 | 50 | 12959.93 | 9400.78 | 36381.64 | 38298.73 |
| HTTP 总 | 50 | 12993.57 | 9425.53 | 36406.41 | 38371.26 |

样本数量：50 题 / 40 可回答 / 10 无答案 / 153 参考要点 / 140 条引用（24 条语义抽查 + 116 条未逐条语义核验）/ 40 次第二模型要点评审调用 / 11 个要点未全覆盖案例复核。

## 5. review flags 与错误分析（`logs/gate5_error_analysis.json`）

下表区分**自动 review flags 与真实错误标签**：`citation_without_annotated_support` 是保守提示（不在标注 gold / 要点关键词内），**不是错误引用率**，也不计入真实错误数。

| 标签 | 题数 | 题号 | 性质 |
| --- | --- | --- | --- |
| `citation_without_annotated_support` | 20 | B04 B07 B09 B10 B13 B14 B17 B18 C01 C03 C04 C06 C09 C10 X01 X03 X05 X07 X08 X09 | review flag |
| `incomplete_key_points` | 11 | B10 B15 B16 B17 C01 C02 C06 X01 X02 X05 X07 | 错误/不足标签 |
| `retrieval_miss` | 5 | C01 C06 X01 X05 X07 | 错误/不足标签 |
| `clean` | **39** | 含全部 10 道无答案题 | 无任何真实错误标签；其中 20 题另有 `citation_without_annotated_support` review flag |
| `generation_error` / `answer_false_refusal` / `false_answer_on_no_answer_question` | 0 | — | 真实错误标签 |

口径变化说明：口径修订前把 review flag 也计入标签，所以 `clean=26`；按评审意见拆分后，`clean` 只反映"无真实错误标签"，为 39，`citation_without_annotated_support=20` 单列为 review flags。真实的 `retrieval_miss=5` / `incomplete_key_points=11` 及所有指标数值均未改变。

主要结论：

1. **瓶颈是固定 top_k=5 下的跨章节/跨文档证据覆盖**。5 个 `retrieval_miss` 中 3 个是跨章节题（X01/X05/X07），另有 2 个概念比较题（C01/C06）。这些题需要同时命中相隔很远的两个及以上片段，标注 gold 片段未进 Top5，但回答仍基于真实候选给出可核对的说法，没有编造。例：C01 缺「访问 O(1) vs O(n)」的对比表 chunk 97；X07 缺堆排序章节 chunk 270/271，改用入堆/出堆成本等效推导 O(n log n)。
2. **要点缺失多为检索覆盖不足，而非幻觉**。B16 明确写「本次提供的片段没有直接给出…复杂度，因此不能依据片段确定」；C06 明确写「没有直接给出快速排序与归并排序是否稳定的明确结论，建议核实」。这是 grounded-v3 约束下的谨慎作答，也是可复现的失败案例。
3. **生成侧要点取舍**：X02 的教材归并排序两阶段 chunk 282 已在 Top5，但回答只取用演示 PDF 第 3 页，导致 1 个要点缺失。
4. **关键词评分的已知误差**：B17 回答第 2 点已表达「左右子树也必须是二叉搜索树」，但 `any_of` 未列该等价说法，被记为未命中；关键词覆盖只衡量要点是否出现，不替代第二模型要点评审与维护者侧 AI 辅助复核 + 原 PDF 文本核对。
5. **引用可定位性与语义支持分开**：140 条引用的 chunk 原文全部可在所标 PDF 物理页找到（`pdf_text_confirmed=140`），这**不等于** 140 条都被语义核实。36 条自动标记 `no_annotated_support` 只是「不在标注 gold / 要点关键词内」的提示；分层抽查 24 条中，14 条这类引用多为教材小结、Q&A、相关章节的补充证据，2 条 `partial` 是原文完整表述落在相邻 chunk（B03[3]、B07[2]），0 条 `unsupported`。其余 116 条未逐条语义核验。

## 6. 复现命令

```bash
PYTHONPATH=backend python tests/gate5_freeze_config.py            # 冻结配置/语料
PYTHONPATH=backend python tests/gate5_resolve_gold.py             # 标注 -> 真实 gold chunk
PYTHONPATH=backend python tests/gate5_eval_run.py                  # 50 题真实 /chat
PYTHONPATH=backend python tests/gate5_eval_score.py                # 指标 + qwen3.7-plus 第二模型要点评审
PYTHONPATH=backend python tests/gate5_citation_spotcheck.py        # 140 条引用对照原 PDF（原文可定位性）
PYTHONPATH=backend python tests/gate5_chunk_course_consistency.py  # chunk 一致性真实 DB 测试
```

证据文件：`logs/gate5_baseline_results.json`（50 条逐题原始记录，含 Top5、答案、引用、耗时、落库 trace）、`logs/gate5_baseline_metrics.json`、`logs/gate5_judge_results.json`、`logs/gate5_citation_support.json`、`logs/gate5_pdf_citation_check.json`、`logs/gate5_error_analysis.json`、`logs/gate5_review_worksheet.txt`、`logs/gate5_baseline_run.log`、`logs/gate5_score_run.log`。

## 7. 边界与不做的事

- 本轮只报告第一轮基线，**没有**根据错误分析去改 chunk/overlap/top_k/检索策略/prompt；按评审意见，后续如要优化应一次只改一个变量并保留可比数据。
- 正确性不是单一模型自评：预先标注要点的确定性关键词覆盖 + 第二模型要点评审（同供应商，非独立第三方）+ 维护者侧逐条复核 / 原 PDF 抽查三者交叉；**维护者侧 AI 辅助复核 + 原 PDF 文本核对**是主依据。复核由维护者侧 AI 助手完成，**不是第三方人类评审**。
- 无答案 10/10 是 grounded-v3 加固后的 in-sample 基线，不代表换措辞、换课程、换资料后的泛化拒答率。
- 未做 UI 改动、未新增教师端、未做公网部署；`docker`/`psql` CLI 与 nginx 容器代理仍未实测。
- 未写任何未实际运行的数字；没有 Hit@1/Hit@10、本报告不含跨轮对比（第 2 轮 TOP_K 单变量对照见 `eval/GATE5_TOPK对照报告.md`）、没有把要点覆盖率当成开放式正确率，也没有把 `no_annotated_support` 直接算成错误引用率。

## 8. 2026-12-26 口径修订说明（按《GATE5_评审意见.md》）

只改表述与计算口径定义，未重跑 50 题、未改变任何已报告的真实数值：

1. 把"140 条引用支持度全部确认"拆分为**引用原文可定位性 140/140** 与**引用语义支持度（分层抽查 24 条：22 supported / 2 partial / 0 unsupported）**，明确其余 116 条未逐条语义核验；`citation_without_annotated_support` 归为 review flags，不是错误引用率。
2. "人工要点评分"改为**参考要点关键词覆盖率（`any_of` 子串匹配）**；**89.79% 是逐题均值**、**138/153 = 90.20% 是微平均**，分开写；"WorkBuddy 人工阅读标注"改为"维护者侧 AI 助手辅助标注，非人类评审"（题集 `meta.annotator` 同步）。
3. "qwen3.7-plus 独立评审"统一改为**第二模型要点评审（同供应商，非独立第三方）**；fully/partially/incorrect 只表示参考要点覆盖。
4. 明确无答案 10/10 是 **grounded-v3 加固后的 in-sample 基线**，不宣称泛化拒答率。
5. `page_hit_at_5` 由"page_start/page_end 等于标注页"改为**页面区间重叠**（`page_start <= page <= page_end`）；`tests/gate5_eval_score.py` 已按此复算，结果仍为 **35/40**，Hit@5 仍为 35/40。
6. 指标键名同步：`keyed_point_scoring` → `reference_point_keyword_coverage`（含 `macro_mean_per_question` / `micro_points_hit_rate`），`independent_judge` → `second_model_point_review`，`error_types` → `review_flags`（`generation_error` 等真实错误标签单列 `error_labels`），`citation_support` → `citation_locatability` + `citation_semantic_spot_check`。

口径修订之后按评审建议做了 TOP_K 5→8 单变量实验并回退到 5，本报告的第一轮基线数字与冻结配置**均未改动**；前后对照、held-out 与决策见 `eval/GATE5_TOPK对照报告.md`。
