# 课程知识库问答平台（学生端 V1）

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

面向大学课程的 **RAG 学习与教学平台**：学生选择自己可见的课程，就该课程的课件/教材 PDF 与 TXT 提问，系统只用检索到的真实片段生成回答，并以 `[n]` 角标给出可点击的来源 —— 文件名、资料版本、PDF 物理页码与片段原文。资料中没有依据时明确拒答，而不是编造。

V1 的定位是「能把一节课的资料变成可核对的问答」，不是通用聊天机器人：没有注册、没有学生上传、没有教师工作台。（逐段流式输出是 `v1.0.0` 之后的第 6 关批次 A 新增能力，见 `PROGRESS.md` §11.9。）资料由维护者在离线目录导入，向量化后按课程隔离检索；所有问答、引用、反馈都真实落在 PostgreSQL 里，可回放、可审计。

**版本**：`v1.0.0`（第 0～5 关验收完成，冻结配置 `grounded-v3` / `TOP_K=5`）。

---

## 0. 快速体验（本机）

按 §4.5 启动后端与前端后，直接打开：

| 入口 | 地址 |
| --- | --- |
| **学生端页面**（打开即自动进入演示会话 → 课程 → 带引用问答，无账号密码登录界面） | **http://127.0.0.1:5173/** |
| FastAPI 接口文档（Swagger UI） | http://127.0.0.1:8000/docs |
| 健康检查 | http://127.0.0.1:8000/healthz |

**本机演示账号**（由维护者 CLI 预置，系统没有注册入口）：

| 用途 | 账号 | 密码 |
| --- | --- | --- |
| 展示 / 日常体验（保留 3 条干净历史） | `gate2_demo` | `<从本机 .env 读取>`（`DEMO_STUDENT_PASSWORD`） |
| 跨学生隔离验证 | `gate2_other` | `<从本机 .env 读取>`（`DEMO_STUDENT_PASSWORD`） |
| 独立 QA 账号（浏览器 E2E 专用） | `gate3_ui_qa` | `<从本机 .env 读取>`（`GATE3_QA_PASSWORD`） |

> 学生端已取消账号密码登录界面：前端打开时自动调用 `POST /auth/demo-login`，由后端用本机 `.env` 的 `DEMO_STUDENT_USERNAME`（默认 `gate2_demo`）/ `DEMO_STUDENT_PASSWORD` 校验并签发同样的 HttpOnly 会话 Cookie；密码不下发到浏览器，其他接口的鉴权与 401 行为不变。顶栏无登出按钮。
>
> 交付文本**不包含任何可登录凭据**：账号名可公开，密码只保存在本机 `.env`（已被 `.gitignore` 排除），登录与 E2E 脚本均在运行时从 `.env` 读取，不写日志、不进证据文件。首次部署请用 `create-student` 自行设置密码（§4.5）；若账号密码曾随文本外发，应立即用 `create-student` 重置。生产环境还应置 `COOKIE_SECURE=true`。

---

## 1. 功能清单与真实截图

| 功能 | 说明 |
| --- | --- |
| 课程与资料 | `GET /courses` 只列已开放课程；课程页显示当前可用资料与解析限制说明 |
| 带引用问答 | `POST /chat` 同步返回 `answer` + `sources[]`（`[n]` 编号、真实 `message_sources.id`、文件名、版本、页码） |
| PDF 页码定位 | 点击 `[n]` 打开来源抽屉，展示片段原文，并可「在新标签打开 PDF 第 N 页」（TXT 只给 snippet，不给 PDF 按钮） |
| 多轮追问 | 最近窗口消息改写为独立检索问题；对话历史按 turn 装配，不重新检索 |
| 反馈 | 对单条回答标记有帮助／未解决／引用不准确，刷新与重新登录后回显 |
| 依据不足拒答 | `insufficient_evidence` + 固定文案 + `sources=[]` |
| 安全渲染 | `markdown-it(html:false)` → DOMPurify → DOM 增强，仅普通文本节点上的 `[n]` 变成引用按钮 |
| 幂等与可恢复 | `client_request_id` 幂等；超时/502 后用同一 ID 重试，问题文本保留在输入框 |
| 维护者离线导入 | CLI 登记文件 → worker 解析/切分/真实 Embedding/原子切换版本；幂等、租约心跳、失败重试 |

以下功能清单以 `v1.0.0` 为准；第 6 关批次 A 追加的引用锚点定位、逐段流式回答与历史主题归类尚未并入本节，详见 `PROGRESS.md` §11.9。

截图均为第 3 关 UI 改版后用真实浏览器（本机 Chrome + playwright-core）对运行中系统拍摄，位于 `logs/gate3_ui_screenshots/`，19 张截图哈希互不相同（证据见 `logs/gate3_ui_evidence.json`）。

**课程列表**（下方登录页截图为 Gate 3 历史证据；当前版本已取消账号密码登录界面，打开即自动进入演示会话）

![登录页（历史）](logs/gate3_ui_screenshots/01_login.png)
![课程列表](logs/gate3_ui_screenshots/02_courses.png)

**Markdown 回答与引用来源抽屉**

![带引用角标的富文本回答](logs/gate3_ui_screenshots/06_markdown_answer.png)
![来源抽屉与 PDF 原文](logs/gate3_ui_screenshots/07_source_drawer_pdf.png)
![PDF 物理页定位](logs/gate3_ui_screenshots/08_pdf_page.png)

**反馈、多轮代码块与窄屏适配**

![反馈选中态](logs/gate3_ui_screenshots/10_feedback_selected.png)
![多轮追问的代码块渲染](logs/gate3_ui_screenshots/09_followup_codeblock.png)
![窄屏布局](logs/gate3_ui_screenshots/15_narrow.png)

---

## 2. 架构与数据流

```mermaid
flowchart LR
  subgraph FE["前端 web/ (Vue 3 + Vite)"]
    UI["CoursesView / ChatView"]
    MD["markdown-it → DOMPurify → [n] 按钮"]
  end
  subgraph API["后端 backend/ (FastAPI)"]
    AUTH["JWT HttpOnly Cookie + 归属校验"]
    CHAT["/chat 编排 · client_request_id 幂等"]
    EMB["EmbeddingProvider 查询向量"]
    RET["Retriever Top5 精确余弦距离"]
    GEN["GenerationProvider qwen3.8-flash"]
    CITE["CitationResolver [n] 校验"]
  end
  subgraph DATA["PostgreSQL 16 + pgvector"]
    T[("documents / document_versions<br/>chunks(embedding)<br/>chat_turns / messages<br/>message_sources / feedback")]
  end
  CLI["维护者 CLI → worker"] -->|"解析 · 切分 · 真实 Embedding · 原子切换"| T
  UI -->|"同源 /api 代理"| AUTH --> CHAT
  CHAT --> EMB --> RET --> T
  RET -->|"5 个真实片段 + 文件名/版本/页码"| GEN
  GEN --> CITE -->|"写 message_sources 快照"| T
  CITE -->|"answer + sources"| MD
  MD -.->|"点击 [n] → GET /sources/{message_sources.id}"| AUTH
```

**一次问答的链路**（与 `ARCHITECTURE.md` §1.2 一致）：

`Vue 3 → FastAPI（认证/归属/幂等）→ PostgreSQL + pgvector（业务数据与向量同库）→ Embedding（与资料同一 `embedding_space_id` 的查询向量）→ Top5 检索（父链课程过滤 + `is_current AND status='ready'` + 精确余弦 `<=>`）→ qwen3.8-flash（`grounded-v3`）→ [n] 引用校验（剔除无效编号、清理悬空角标、写 `message_sources` 快照）→ 原文页码 / PDF 第 N 页`

导入侧：`维护者 CLI import` → `worker` 用 `FOR UPDATE SKIP LOCKED` 领任务 → PyMuPDF 逐页解析/TXT 分段 → `Chunker(800/120)` → 真实 `text-embedding-v4`（1024 维）→ 单事务原子切换 `ready/current` 版本。历史引用固定读自己版本的 `storage_path`，不受新版本影响。

---

## 3. 技术栈与目录结构

| 层 | 技术 |
| --- | --- |
| 前端 | Vue 3.5、Vite 6、TypeScript 5.7、vue-router 4、markdown-it 15、DOMPurify 3、playwright-core（E2E） |
| 后端 | Python 3.13、FastAPI 0.115、Pydantic v2、SQLAlchemy 2、Alembic、psycopg3、uvicorn、httpx、PyMuPDF、argon2-cffi |
| 数据 | PostgreSQL 16 + pgvector（`VECTOR(1024)`）；迁移 `0001_initial`、`0002_import_idempotency_key`、`0003_message_sources_anchor` |
| 模型 | OpenAI-compatible Embedding `text-embedding-v4`（1024 维）；生成 `qwen3.8-flash`；要点评审 `qwen3.7-plus`（同供应商） |
| 部署描述 | `docker-compose.yml` + `docker/backend.Dockerfile` / `docker/web.Dockerfile` + `web/nginx.conf`（**未实测**，见 §7） |

```
.
├── README.md                  # 本文件（面向使用者的总入口）
├── ARCHITECTURE.md            # 架构与 RAG 合同（冻结口径）
├── RAG_TEST_PLAN.md           # 测试与评估设计
├── PROGRESS.md                # 各关实施与证据记录
├── RUNBOOK_GATE1.md           # 第 1 关离线导入运行手册（Compose 路径，本机未验证）
├── .env.example               # 环境变量样例（占位值，不含真实凭据）
├── docker-compose.yml / docker/
├── backend/
│   ├── app/api/               # FastAPI 路由、schema、错误语义、鉴权
│   ├── app/rag/               # chunker / retriever / prompt / citations / chat
│   ├── app/providers/         # EmbeddingProvider / GenerationProvider
│   ├── app/ingest/            # importer / worker / evidence / storage
│   ├── app/cli.py             # 维护者 CLI
│   ├── app/config.py / db.py / sql.py / dotenv.py
│   ├── alembic/               # 迁移脚本
│   └── requirements.txt
├── web/
│   ├── src/views|components|api|stores|utils/
│   ├── tests/browser_e2e_gate3.mjs
│   ├── vite.config.ts / nginx.conf / package.json
│   └── .env.example
├── tests/                     # unittest / pytest / HTTP E2E / 评估与扫描脚本
├── eval/                      # 50 题标注集、held-out 集、两份评测报告
├── logs/                      # 真实运行证据、截图、指标 JSON、diff
└── data/ingest|storage/       # 维护者资料目录（内容默认忽略，仅保留演示 PDF）
```

---

## 4. 从零启动

### 4.1 前置依赖

- Python **3.13**；Node.js（能运行 Vite 6）；npm
- 一个可用的 **PostgreSQL 16 + pgvector** 实例（本机或容器；`vector` 扩展需可用）
- 真实 OpenAI-compatible **Embedding API** 与 **Chat API** 凭据；模型为 `text-embedding-v4`(1024 维) 与 `qwen3.8-flash`
- 获准使用的课程 PDF/TXT 文件；浏览器 E2E 另需本机 Chrome
- 浏览器访问 `http://127.0.0.1:5173/`，后端 `http://127.0.0.1:8000`（`/healthz`、`/docs`）

> 项目**不使用假向量、随机数或哈希冒充 Embedding**；缺少真实凭据时 `probe` 会硬失败，这是预期行为，不要用占位 Key 绕过。

### 4.2 安装与环境变量

```bash
git clone <your-repo-url> && cd "AI Knowledge Base Q&A Platform"
python -m pip install -r backend/requirements.txt
cd web && npm ci && cd ..
cp .env.example .env      # .env 已被 .gitignore 忽略，绝不提交
```

编辑本机 `.env`（每个 `KEY=VALUE` 独占一行，不能粘在注释行后）：

| 变量组 | 必须填写 |
| --- | --- |
| 数据库 | `POSTGRES_DB`、`POSTGRES_USER`、`POSTGRES_PASSWORD`、`DATABASE_URL`（本机非 Compose 运行指向真实 `localhost:5432` 实例） |
| Embedding | `EMBEDDING_API_KEY`、`EMBEDDING_BASE_URL`、`EMBEDDING_BASE_URL_ID`、`EMBEDDING_MODEL`、`EMBEDDING_MODEL_VERSION`、`EMBEDDING_DIM`（**以 `probe` 实测维度为准**） |
| 生成 | `GENERATION_API_KEY`、`GENERATION_BASE_URL`、`GENERATION_BASE_URL_ID`、`GENERATION_MODEL` / `_MODEL_VERSION` |
| 认证 | `JWT_SECRET`（随机生成）；`COOKIE_SECURE` 在生产置 `true` |
| 测试专用（只在本机 `.env`，不提交、不写进任何交付文本） | `DEMO_STUDENT_PASSWORD`（HTTP E2E）、`GATE3_QA_USERNAME` / `GATE3_QA_PASSWORD`（浏览器 E2E 独立 QA 账号）；账号名见 §0，**密码值从本机 `.env` 读取** |
| 冻结配置（**不要改**） | `PROMPT_VERSION=grounded-v3`、`TOP_K=5`、`CHUNK_SIZE=800`、`CHUNK_OVERLAP=120`、`EMBEDDING_DIM=1024` |

`app/dotenv.py` 会在 CLI 与 Alembic 启动时自动向上查找最近的 `.env` 并加载，结果只输出键名不输出值；已有 shell 环境变量优先。

```bash
PYTHONPATH=backend python -m app.cli probe     # 期望 ok=true、实测维度一致、模型身份已验证
PYTHONPATH=backend python -m app.cli chat-probe
```

### 4.3 数据库迁移

```bash
PYTHONPATH=backend python -m app.cli upgrade   # 期望 alembic_version=0003_message_sources_anchor
```

`alembic.ini` 路径按 `cli.py` 所在目录解析，与当前工作目录无关。Compose 路径由一次性 `migrate` job 完成（见 `RUNBOOK_GATE1.md`，本机未实测）。

### 4.4 创建课程、学生与导入资料

```bash
# 课程与学生账号由维护者 CLI 预置（Argon2id 哈希），无注册入口
PYTHONPATH=backend python -m app.cli create-course --code DS2026 --name 数据结构 --open
PYTHONPATH=backend python -m app.cli create-student --username <学生账号> --password=<本机设置>

# 把获准资料放进受控目录（默认 data/ingest/，容器路径 /data/ingest/）
PYTHONPATH=backend python -m app.cli import --course DS2026 --file data/ingest/<资料文件名>.pdf
PYTHONPATH=backend python -m app.cli worker            # 单次领取；--loop 常驻
PYTHONPATH=backend python -m app.cli status --course DS2026
```

`status` 从 `pending` 变为 `ready` 且 `is_current=true`、`chunks == vectorized > 0` 才算导入完成；重复 `import` 同文件返回 `created=false`（幂等）。失败用 `retry --version <id>` 显式重试。容器内路径用 `/data/ingest/...`，`INGEST_DIR` / `DOC_STORAGE_DIR` 控制挂载目录。

本仓库附带一份**自编的 3 页演示用复习范围 PDF**：`data/ingest/数据结构期末复习范围_演示用.pdf`（见 §7 已知限制）。

### 4.5 启动后端与前端

```bash
# 终端 A：后端（本机）
PYTHONPATH=backend python -m uvicorn app.api.main:app --host 127.0.0.1 --port 8000
# 终端 B：前端（Vite 把 /api 同源代理到 127.0.0.1:8000）
cd web && npm run dev
```

打开 `http://127.0.0.1:5173/`，前端会自动以 `.env` 中的演示学生（`gate2_demo`）建立会话，直接进入课程页，无需输入账号密码。`npm run build` 可产出静态构建；`VITE_API_BASE` 默认 `/api`，`VITE_PROXY_TARGET` 默认 `http://127.0.0.1:8000`。

---

## 5. 如何运行测试与评估脚本

以下命令均在仓库根目录执行，除标注外不需要真实模型/数据库。

```bash
# 单元测试（最终回归：unittest 145 OK / pytest 145 passed + 353 subtests）
python -m compileall -q backend tests
python -m unittest discover -s tests -p "test_*.py" -v
python -m pytest -q tests

# HTTP 端到端：需要运行中的后端 + 真实 DB/模型 + .env 的 DEMO_STUDENT_PASSWORD
PYTHONPATH=backend python tests/http_e2e_gate2.py        # 最终 113 条记录 / 60 项断言

# 浏览器端到端：需要前端、后端、本机 Chrome + .env 的 GATE3_QA_PASSWORD
cd web && node tests/browser_e2e_gate3.mjs && cd ..      # 最终 104 条记录 / 57 项断言 / 19 张截图
# 可选：GATE3_BASE_URL、GATE3_CHROME 覆盖默认地址与 Chrome 路径

# 前端静态检查与构建
cd web && npm run typecheck && npm run build && cd ..

# 交付密钥扫描（只输出键名与计数，不打印任何凭据）
PYTHONPATH=backend python tests/gate4_secret_scan.py     # 交付收尾：268 个文本文件、0 匹配
```

**评估脚本**（`tests/gate5_*`，会调用真实 `/chat`、产生真实费用与落库记录，收尾阶段不再重跑）：

```bash
PYTHONPATH=backend python tests/gate5_freeze_config.py            # 冻结配置/语料
PYTHONPATH=backend python tests/gate5_resolve_gold.py             # 标注 → 真实 gold chunk
PYTHONPATH=backend python tests/gate5_eval_run.py                  # 50 题真实 /chat（可 --top-k / --question-set / --out）
PYTHONPATH=backend python tests/gate5_eval_score.py                # 指标 + qwen3.7-plus 第二模型要点评审
PYTHONPATH=backend python tests/gate5_citation_spotcheck.py        # 140 条引用对照原 PDF（原文可定位性）
PYTHONPATH=backend python tests/gate5_chunk_course_consistency.py  # chunk 课程归属一致性（真实 DB）
PYTHONPATH=backend python tests/gate5_heldout_verify.py            # held-out 标签在真实语料核验
PYTHONPATH=backend python tests/gate5_heldout_score.py             # held-out 拒答评分
PYTHONPATH=backend python tests/gate5_topk_compare.py               # TOP_K 前后对照
PYTHONPATH=backend python tests/gate5_topk_token_usage.py           # 真实 token 用量对照
```

`gate5_eval_run.py` 每次先核对源文件哈希与语料版本，漂移即中止。完整复现命令见 `eval/GATE5_基线报告.md` §6 与 `eval/GATE5_TOPK对照报告.md` §6；测试设计见 `RAG_TEST_PLAN.md`。

---

## 6. 真实评测摘要（口径严格按终审修订）

数据来自 50 题标注集（`eval/gate5_question_set.json`）的**第一轮冻结基线**：同 50 次真实 `/chat`（真实 pgvector 检索 + 真实 `qwen3.8-flash` 生成 + 真实 PostgreSQL 落库），40 道可回答 / 10 道资料中无答案。冻结配置：`grounded-v3`、`TOP_K=5`、`text-embedding-v4` 1024 维、chunk 800/120。原始记录 `logs/gate5_baseline_results.json`，指标 `logs/gate5_baseline_metrics.json`，完整报告 `eval/GATE5_基线报告.md`。

| 指标 | 结果 | 口径 |
| --- | --- | --- |
| **Hit@5** | **35/40 = 87.50%** | Top5 `chunk_id` 与标注 `gold_chunk_ids` 有交集；页码级 Hit@5（页面区间重叠）同为 35/40 |
| **参考要点关键词覆盖率** | **逐题均值 89.79%**；**微平均 138/153 = 90.20%** | `any_of` 子串匹配预先标注要点；两个百分比口径不同、分开列出；**不是正确率** |
| **无答案正确拒答** | **10/10** | `insufficient_evidence` + 固定文案 + `sources=[]`；是 **grounded-v3 加固后的 in-sample 基线，不宣称泛化拒答率** |
| **引用原文可定位性** | **140/140** `pdf_text_confirmed` | 用 PyMuPDF 对照所标 PDF 物理页文本、按 12 字 shingle 重叠确认；证明的是来源可定位/文本一致，**不是语义支持率** |
| **引用语义支持（仅分层抽查 24 条）** | **22 supported / 2 partial / 0 unsupported** | 其余 **116 条未逐条语义核验**；抽查由维护者侧 AI 助手逐条阅读回答、chunk 原文与原 PDF 页文本完成 |
| 第二模型要点评审 | `qwen3.7-plus`：fully 25 / partially 15 / incorrect 0 | 只判断参考要点覆盖；**同供应商（阿里云百炼）、非独立第三方**，未做事实审计，不能写成「40/40 完全正确」 |
| 平均 / p95 HTTP 总耗时 | 12993.57 / 36406.41 ms | 真实 `messages.latency_ms`；同步非流式 |

**评审主体说明**：题集标注、逐条复核与语义抽查均由**维护者侧 AI 助手辅助**完成，并配合**原 PDF 文本核对**；**非人类评审、非第三方人类评审**。`citation_without_annotated_support` 是保守 review flag，**不是错误引用率**。`clean=39` 只表示无真实错误标签。

**TOP_K 5→8 单变量实验与回退**：只改运行时 `TOP_K`，其余 prompt、chunk、检索策略、模型、资料版本与 8 个源文件 SHA 全部不变，同 50 题各 50 次真实 `/chat`。结果 **Hit@5 不变（35/40）**、页码级 Hit@5 不变；收益只来自第 6–8 个候选（`Hit@full_k` +4）且集中在 5/40 题（含 X04 退步）；**成本约 +41%**（生成平均耗时 +41.15%、HTTP 总平均 +40.30%，真实 `total_tokens` +36.83%）；拒答侧与引用抽查均无额外收益。判定**无明显收益，已回退 `TOP_K=5`**，TOP_K=8 全量记录保留为可审计的 negative experiment。详见 `eval/GATE5_TOPK对照报告.md`、`logs/gate5_topk_comparison.json`。另做 10 道未见过的无答案问法 held-out（`eval/gate5_heldout_set.json`），TOP_K=8 与最终 TOP_K=5 均 10/10 正确拒答；该组不与基线合并统计，不宣称通用拒答率。

**最终回归**：unittest 145 OK、pytest 145 passed + 353 subtests、HTTP E2E 113/60、浏览器 E2E 104/57 + 19 张截图哈希全不同、`npm run build` exit 0；TOP_K 实验轮密钥扫描 267 个文本文件 0 匹配，加入 README 后的交付收尾扫描为 268 个文本文件 0 匹配。

---

## 7. 已知限制

1. **演示资料是自编的，不是真实考试范围**：`data/ingest/数据结构期末复习范围_演示用.pdf` 为项目自编 3 页案例资料，用于演示「资料明确写出教师/课程发布范围时才能回答」，`grounded-v3` 的 B 类问题约束也以此验证；它**不是任课教师发布的真实考试范围**。
2. **Docker Compose / nginx / 公网部署未实测**：本机（2026-12-26）无 `docker` / `docker compose` 命令、无 Docker Desktop，`compose config`/`build`/`up` 与 `web/nginx.conf` 的容器代理**均未运行验证**；`docker-compose.yml`、`RUNBOOK_GATE1.md` 只是已编写的部署描述，不能据此声称部署通过。实际验证过的启动方式是本机 Python/Node 进程 + 本机 PostgreSQL/pgvector。
3. **不夸大评测口径**：不把参考要点关键词覆盖率当正确率，不把引用原文可定位性当语义支持率，不把 Hit@5 当回答正确率；无答案 10/10 是 in-sample，held-out 只有 10 道负例，均不构成泛化保证；标注、复核与第二模型评审都不是独立第三方人类评审。
4. **V1 功能边界**：无注册、无学生上传、无教师端、无关键词/混合检索、无重排序、无 OCR、无学情统计；资料仅 PDF/TXT。（`v1.0.0` 无流式输出，第 6 关批次 A 已新增，但首字时间仍偏慢，见 `PROGRESS.md` §11.9。）
5. **性能与成本**：同步生成，平均 HTTP 总耗时约 13 秒、p95 约 36 秒；`TOP_K` 提高会显著增加上下文与生成成本（见 §6）。
6. **日志与证据文件较大**：`logs/` 保留了各关真实运行日志、diff、指标 JSON 与截图用于审计，包含业务数据但不包含凭据；`.env`、`web/node_modules/`、`.venv/`、`web/dist/`、`__pycache__/`、`.pytest_cache/` 与 `data/ingest/*`（演示 PDF 除外）、`data/storage/*` 均由 `.gitignore` 排除。
7. **凭据与 Git 历史**：交付文本与代码不含 API Key、JWT 密钥、数据库口令或可登录学生密码。README §0 早期曾误列两个演示账号的明文密码并推送到远端，本轮已删除为 `<从本机 .env 读取>` 占位符并重置 `gate2_demo`、`gate3_ui_qa`（及共用密码的 `gate2_other`）的密码；历史提交里残留的旧值**已失效**。若仓库转为公开或迁移到非本机环境，仍建议用 `create-student` 再设一遍密码。

---

## 8. 文档索引

| 文档 | 内容 |
| --- | --- |
| `ARCHITECTURE.md` | 模块边界、数据模型、状态机、`embedding_space_id`、接口与 `/chat` 合同、各关契约 |
| `RAG_TEST_PLAN.md` | 测试设计、评测口径与第 5 关评估方案 |
| `PROGRESS.md` | 各关实施记录、真实命令与结果 |
| `RUNBOOK_GATE1.md` | 离线导入与 Compose 启动手册（Compose 路径未实测） |
| `eval/GATE5_基线报告.md` | 50 题第一轮冻结基线完整报告与口径修订说明 |
| `eval/GATE5_TOPK对照报告.md` | TOP_K 5→8 单变量实验、held-out 与回退决策 |

---

## 9. 开源说明

- **许可证**：[MIT](LICENSE)（Copyright © 2026 dingqiheng-6356）。你可以自由使用、修改、分发与商用，只需保留版权声明与许可声明。
- **不含凭据**：仓库不包含 `.env`、API Key、JWT 密钥、数据库口令或可登录学生密码；`.env.example` 只有占位符。使用本项目需自行申请 Embedding / 生成模型服务并填写本机 `.env`，相关费用与供应商条款由使用者自行承担。
- **学生端无登录界面**：前端打开时通过 `POST /auth/demo-login` 自动建立演示学生会话；该接口由后端用本机 `.env` 的 `DEMO_STUDENT_PASSWORD` 校验并签发 HttpOnly 会话 Cookie，未配置时返回 503。公开部署前请自行设置强密码、`COOKIE_SECURE=true`，并评估是否保留该自动登录入口。
- **演示数据**：`data/ingest/数据结构期末复习范围_演示用.pdf` 为项目自编演示资料，非真实考试范围；`logs/` 中的日志、指标与截图用于工程审计，包含演示账号名和演示课程数据，但不含凭据。
- **模型服务与第三方依赖**：仓库中的代码与文档按 MIT 许可提供；所依赖的第三方库、模型服务与数据各自遵循其原有许可/服务条款。
- **问题与贡献**：欢迎通过 GitHub Issues 反馈问题或提交 Pull Request；提交前请先运行 `pytest -q` 与前端 `npm run typecheck`，并确认未包含任何本机密钥或个人敏感信息。
