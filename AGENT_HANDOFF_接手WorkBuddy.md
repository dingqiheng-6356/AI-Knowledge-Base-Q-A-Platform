# 接手说明：从 WorkBuddy 转交给新的代码 Agent

你把这份文件 + 项目目录交给新的 Agent 即可。项目路径：`D:\AI Knowledge Base Q&A Platform`。当前时间：2026-12-26 下午。

## 先读哪些文件

按顺序读：

1. `README.md`（启动、账号、测试命令、功能）
2. `PROGRESS.md` 的 §11.9（批次 A：引用锚点、真流式、历史归类）和 §11.10（TTFT 单变量实验）
3. `ARCHITECTURE.md`、`RAG_TEST_PLAN.md` 的对应章节
4. `eval/GATE5_基线报告.md`、`eval/GATE6_*` / `logs/gate6_ttft_report.md`
5. 如能拿到评审附件，再读 `GATE6_TTFT复审与确认方案.md`（与本次接手最相关）

## 项目现在到哪了

这是一个大学课程 RAG 知识库问答平台（学生端 V1），Vue3 + FastAPI + PostgreSQL/pgvector + 真实 Embedding/LLM，已经通过 Gate0–5 和 Gate6 批次 A。

当前 Git 状态（2026-12-26 15:34 已核实）：

- 已提交 HEAD：`09c6402`（批次 A：引用锚点、真流式、历史归类、README 密码清除）
- 本地 `main` 比 `origin/main` 领先 1 个提交，尚未 push
- **工作区不干净，有 21 个未提交项 = 刚完成的 TTFT 实验代码与证据**：
  - 修改：`backend/app/api/routes.py`、`backend/app/providers/generation.py`、`tests/test_gate6_batch_a.py`、`PROGRESS.md`、日志等
  - 新增：`tests/gate6_ttft_run.py`、`tests/gate6_ttft_score.py`、`eval/gate6_ttft_preregistration.json`、`logs/gate6_ttft_*`（capability、raw_results、comparison、report、judge、guard 等）

**不要 reset/丢弃这些未提交更改。它们已经复审通过，下一步要先提交 checkpoint。**

## 已完成的结论

- 2026-12-24 的 50 题基线：Hit@5 35/40=87.50%；关键词要点覆盖逐题均值 89.79%、微平均 90.20%；无答案 10/10；引用原文可定位 140/140，语义抽查24条=22 supported/2 partial/0 unsupported（其余116未做逐条语义判断）；第二模型评审同供应商非独立；标注由 AI 助手辅助，不是人类评审。
- v3 规则：考试范围/复习重点类问题必须有资料直接写明，否则拒答。演示 PDF 明确标注“项目演示资料，不是任课教师真实考试范围”。
- 批次 A 已提交：引用锚点、真正流式 `/chat/stream`、历史按主题分类。TTFT 仍慢。
- TTFT 试点（12题，24次真实 /chat/stream）：
  - A thinking-on：TTFT 中位 10,991.96ms；总耗时中位 13,688.30ms。
  - B thinking-off（仅 `enable_thinking=false`）：TTFT 中位 1,016.73ms；总耗时中位 4,368.83ms。
  - TTFT 中位降约 90.75%，总耗时中位降约 68.08%；质量试点未见系统性下降（关键词覆盖逐题均值均 0.925，第二模型 fully A 6 / B 7，无 incorrect；2 道无答案题两臂均正确拒答）。
  - 当前 `.env` **未改**，运行态已恢复 thinking-on；实验开关只在进程 `GATE6_TTFT_EXPERIMENT=1` 时生效，`X-Gate6-Thinking: off` 是实验头，当前进程没有开这个开关。
  - 该实验是试点，**尚未做完整 50 题确认，不能直接宣布长期启用**。

## 接手后的第一件事：提交 TTFT 实验 checkpoint

复审意见已经批准：

- 读取 `git status` / `git diff`，确认上述修改和证据都是 TTFT 实验的；
- 重新跑一次现有密钥扫描（README 不能出现真实密码，`.env` 不进 diff）；
- commit 当前工作区（建议信息：`exp(gate6): TTFT thinking-off pilot, 12q A/B, evidence`）；
- 不要 force-push，不要移动/覆盖 v1.0.0 tag；正常 push 可在确认后做。

## 第二件事：完整 50 题确认（只测一个变量）

## 冻结与不要动

保持：`PROMPT_VERSION=grounded-v3`、`TOP_K=5`、chunk 800/120、`text-embedding-v4` 1024维、生成模型 `qwen3.8-flash`、资料版本、UI、检索、题集（原 `eval/gate5_question_set.json`）。

只允许改运行时推理开关：B 臂 `enable_thinking=false`；A 臂当前 thinking-on。不要一边关思考一边改 prompt、TopK、chunk 或模型。

## 完整确认要怎么做

1. 原 50 题、真实 `/chat/stream`，A/B 两臂，每题各自新会话；
2. **顺序平衡**：建议奇数题 A→B，偶数题 B→A（或运行前预先固定的随机顺序）；不要看结果再换题；
3. 记录每题 TTFT（请求开始→第一个经 sanitizer 的可见 delta）、总耗时、tokens/reasoning_tokens、status、sources；**不记录、不展示 reasoning_content / 思维链文本**；
4. 比较：Hit@5、页码级 Hit@5、关键词要点覆盖（逐题均值/微平均）、第二模型要点评审、无答案拒答、引用可定位性/语义抽查、错误标签、平均/中位/p95 延迟、总 tokens；
5. 可另跑 10 道 heldout 无答案题（`eval/gate5_heldout_set.json`）作为护栏，单独报告，不并入50题；
6. 确认门槛：无 incorrect、无无答案误答、无错误拒答、无无效引用；关键词覆盖不得明显下降；TTFT 中位数降≥30%，总耗时中位数降≥20%；
7. 如果大面积质量退化 → 回退 thinking-on 并如实报告负结果。不要隐藏失败。
8. 如果确认通过，再改成正式配置（比如 Settings/env 的 `GENERATION_ENABLE_THINKING=false`），**移除生产路径里的 `X-Gate6-Thinking` 实验头**与实验专用 ContextVar，更新 `.env.example`、ARCHITECTURE、RAG_TEST_PLAN、README、PROGRESS，并做烟雾验证。

完整确认的结果先交回评审，不要直接进入批次 B（“用课本规则做新题”的 grounded-v4 还没做）。

## 环境/命令注意

- Python 可用项目虚拟环境：`D:\AI Knowledge Base Q&A Platform\.venv\Scripts\python.exe`（之前 WorkBuddy 用的 `C:/Users/pc/.workbuddy/binaries/python/versions/3.13.12/python.exe` 也可能还在，但优先用项目 .venv）。
- 全局 `python` 曾经不可用（exit 127），不要用裸 `python`。
- 运行命令前 `cd` 到项目目录；后端需要 `PYTHONPATH=backend` 的 README 说明为准。
- 服务地址：前端 `http://127.0.0.1:5173/`，后端 `http://127.0.0.1:8000/`，健康检查 `http://127.0.0.1:8000/healthz`；如果已停，按 README 用绝对路径 Python 重启 uvicorn、`npm run dev` 启动 Vite。
- `.env` 只有本机有，**不要打印值、不要复制进日志或证据、不要提交**。演示/QA 账号密码在 `.env` 中；旧泄漏密码已轮换失效，Git 历史不用改。
- Windows 控制台中文可能乱码；读取文件/输出请指定 UTF-8（或写入文件后用读文件工具看）。

## 当前评审立场（不要让新模型把这个理解成可以扩范围）

- 当前项目不需要也不使用 ChatGPT 作为运行时模型；运行时是 `text-embedding-v4` + `qwen3.8-flash`。
- 评测要如实区分：关键词覆盖≠正确率；原文可定位性≠语义支持率；AI辅助标注≠人类第三方评审；无答案10/10是in-sample；TOP_K=8 无效已回退。
- 不要新增教师端/上传UI/OCR/混合检索/重排/流式之外的V1外功能；不要把未做的写成做完。

## 给新 Agent 的第一条消息（可直接粘贴）

```text
请接手一个已经在验收中的项目，工程路径 D:\AI Knowledge Base Q&A Platform。你是接手 WorkBuddy 的工程 Agent，不是从零重做。
先读随附的《AGENT_HANDOFF_接手WorkBuddy.md》，然后读项目 README.md、PROGRESS.md §11.9/§11.10、eval/GATE5_基线报告.md、logs/gate6_ttft_report.md，最后看 git status 和 diff。
现状：HEAD 09c6402，工作区有已复审通过但未提交的 TTFT 实验代码/证据（21个未提交项）；不要 reset/丢弃。
第一任务：确认密钥扫描0命中、.env不在diff后，把当前 TTFT 实验 checkpoint 本地 commit；不要 force-push。
第二任务：做 TTFT 完整50题确认，A=thinking-on，B=仅 enable_thinking=false；原50题原 /chat/stream，各题新会话，奇数题 A→B、偶数题 B→A 做顺序平衡。保持 grounded-v3、TopK5、chunk800/120、text-embedding-v4 1024、qwen3.8-flash、资料版本、题集全部不变；只改这一变量。记录TTFT/总耗时/tokens/reasoning_tokens/status，均不得记录或展示思维链。按上一轮同样口径比较质量并加 held-out 10 道无答案题护栏。不能大面积质量下降；通过后才考虑把开关做成正式配置并移除 X-Gate6-Thinking 实验头。未通过就回退并如实报告。
现在不要进入批次 B，也不要改 prompt、检索、TopK、chunk、embedding、模型、资料或 UI。不能伪造结果。先告诉我你读到的当前状态和计划。
```
