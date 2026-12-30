# 项目进度（第 2 关：最小 RAG 闭环 → 正式 FastAPI 后端，提交复审）

更新时间：2026-12-24。当前阶段：**第 2 关最小闭环验收通过 → 按《GATE2_评审意见.md》修完 P0-A/B/C 与其他问题 → 完成正式 FastAPI 后端并取得真实 HTTP 端到端证据；未做学生端页面、未进入第 3 关、未做效果评估**。§1–§7 是第 1 关收尾历史记录，§8 是最小闭环记录，§9 是本轮（评审修复 + 正式 API）的真实执行记录。

真实 `.env` 修正后（`.env` 里 `EMBEDDING_PROVIDER=openai_compatible` 为独立有效行），CLI 与 Alembic 通过新增的 `backend/app/dotenv.py` 原生加载，已不需要命令行临时覆盖变量。真实 PostgreSQL 16 + pgvector、真实 Embedding 凭据与获准资料均已可用，上一轮"依赖/DB/凭据/资料"阻塞已解除；**但 `/chat` 生成、向量检索与效果评估一律未做，36 个完整 T 用例仍全部「未执行」，没有任何评估结果**。

## 1 本轮五项任务逐项结果

| 任务 | 结果 | 证据 |
| --- | --- | --- |
| ① 用真实 `.env` 重跑 probe | 新增标准库 `.env` 加载器（`app/dotenv.py`），`cli.main()` 与 `alembic/env.py` 自动加载；已有 shell 变量优先、只输出键名不输出值、容忍 1 行无 `=` 的说明文字。干净 shell、无临时覆盖变量下 `probe` 返回 `ok=true`，真实模型 `text-embedding-v4`、实测 1024 维、独立身份校验与观测指纹均通过 | `logs/gate1_probe_real.log`；`backend/app/{dotenv,cli}.py`、`backend/alembic/env.py` |
| ② 新增 0002 迁移 | **未修改 `0001_initial.py`**（真实库已执行过）。新增 `0002_import_idempotency_key.py`：`down_revision=0001_initial`，`drop_constraint(uq_dv_import_idempotency)` 后以 `(document_id, content_sha256, chunker_version, chunk_size, chunk_overlap, embedding_space_id)` 重建，与 `importer.register_import()` 的六列查询逐列一致；新键更严格，已有数据不会违反；`downgrade()` 可回退并在存在仅切分配置不同的行时明确失败 | `backend/alembic/versions/0002_import_idempotency_key.py`、`logs/gate1_migration_offline.sql` |
| ③ 真实库执行并验证 | 在真实 PostgreSQL 执行 `upgrade head` 到 `0002_import_idempotency_key`；用事务内插入 + 整体回滚做正反验证：六列约束定义正确；旧 4 列相同但 `chunk_size=400/overlap=60` 的插入被接受（旧约束会拒绝），六列重复两次都被拒绝；版本数 2、chunk 数 426 不变 | `logs/gate1_0002_upgrade.log`、`logs/gate1_0002_verify.log`、`tests/verify_0002_real_db.py` |
| ④ 完整测试 + 重新采集证据 | 60 个单元测试双跑通过；离线 DDL 编译通过；用真实 `.env` 重新采集一条真实 evidence；另做真实 `import` 幂等复跑（`created=false`，端到端证明 importer 查询与 DB 一致） | `logs/gate1_tests.log`、`logs/gate1_pytest.log`、`logs/gate1_import_idempotency.log`、`logs/gate1_evidence.json` |
| ⑤ 文档与提交 | 更新 `PROGRESS.md`、`RAG_TEST_PLAN.md`（§1/§2/§6/§9）、`ARCHITECTURE.md`（§2/§2.1 幂等键口径）；生成源码 diff 与日志并扫描密钥 | 本文件、`RAG_TEST_PLAN.md` §9、`logs/gate1_diff.patch` |

## 2 实际运行的命令与结果（真实日志）

所有 `PYTHONPATH=backend python -m app.cli …` 命令均未带任何 `DATABASE_URL/EMBEDDING_*` 等临时覆盖变量；执行前 shell 环境检查为空（`logs/gate1_probe_real.log` 开头）。

| 命令 | 结果 | 日志 |
| --- | --- | --- |
| `PYTHONPATH=backend python -m app.cli probe` | exit 0，`ok=true`；`space_id=b8d03f672e93e11108ae67d4d193f64b`、`measured_dim=1024`、`observed_model=text-embedding-v4`、`model_identity_verified=true`、`full_fingerprint_verified=true`、`current_versions=2`；`dotenv.loaded=true`、30 个键名、1 行跳过 | `logs/gate1_probe_real.log` |
| `PYTHONPATH=backend python -m app.cli upgrade` | exit 0，`Running upgrade 0001_initial -> 0002_import_idempotency_key`；`alembic_version=0002_import_idempotency_key` | `logs/gate1_0002_upgrade.log` |
| `PYTHONPATH=backend python tests/verify_0002_real_db.py` | exit 0，`RESULT: PASS`；`UNIQUE (document_id, content_sha256, chunker_version, chunk_size, chunk_overlap, embedding_space_id)`；CASE A 接受、CASE B/C 拒绝、探针行回滚 | `logs/gate1_0002_verify.log` |
| `PYTHONPATH=backend python -m app.cli import --course DS2026 --file data/ingest/data_structures_hello_algo.pdf` | exit 0，`created=false`，命中 `version_id=1/version_no=1`，未新建版本 | `logs/gate1_import_idempotency.log` |
| `PYTHONPATH=backend python -m app.cli evidence --version 1` | exit 0，`ok=true`，见 §3 | `logs/gate1_evidence.json`、`logs/gate1_evidence.log` |
| `python -m compileall -q backend tests` | exit 0 | `logs/compile.log` |
| `python -m unittest discover -s tests -p "test_*.py" -v` | **60 tests OK**（exit 0） | `logs/gate1_tests.log` |
| `python -m pytest -q tests` | **60 passed** | `logs/gate1_pytest.log` |
| `PYTHONPATH=backend python -m alembic -c backend/alembic.ini upgrade head --sql` | exit 0，302 行 DDL：`VECTOR(1024)`、11 个 `CREATE TABLE`、3 个触发器、部分唯一索引、延迟 FK，以及 0002 的 `DROP CONSTRAINT` + 六列 `ADD CONSTRAINT` | `logs/gate1_migration_offline.sql` |
| `git diff -- . ':(exclude).workbuddy'` | 生成本轮源码 diff | `logs/gate1_diff.patch`、`logs/gate1_diff_stat.txt` |

**仍然不可用**：`docker` / `psql` 命令（`command not found`）；PostgreSQL 是本机已运行的实例，不是通过 Compose 启动，因此 `docker compose up` 与 `docker compose logs migrate` 未执行。

## 3 一条真实导入的 RAG 证据（重新采集）

来源：`PYTHONPATH=backend python -m app.cli evidence --version 1`，输出 `logs/gate1_evidence.json`（同时保存 `logs/gate1_evidence.log`）。

| 字段 | 真实值 |
| --- | --- |
| chunk | `chunk_id=1`、`chunk_index=0`、`page_start=2`、`page_end=3`、`content_sha256=60975621510aa8626fc918e1560820612b78dc53e407831efe34f396eceb00fe` |
| 切分 | `chunker_version=para-char-v1`、`chunk_size=800`、`chunk_overlap=120` |
| 向量 | `vector_dims(embedding)=1024`（实测，非推测）；chunk 与版本行 `embedding_space_id=b8d03f672e93e11108ae67d4d193f64b` |
| 版本 | `version_id=1`、`version_no=1`、`status=ready`、`is_current=true`、`embedding_dim=1024` |
| 模型 | `openai_compatible` / `text-embedding-v4`；`processing_report` 有 40 个真实批次，每批 `observed_model`、`measured_dim=1024`、`space_id`、耗时、`model_identity_verified=true`；`chunk_count=399`，`verification={chunks:399, space_id:b8d03…, measured_dim:1024}` |
| 资料 | `data_structures_hello_algo.pdf`，版本隔离路径 `data/storage/1/2/v1/7a1bb221fe4e.pdf` |

这是**离线导入主链路已被真实模型与真实数据库验证**的证据，不是 RAG 效果评估证据。输出中不含 API Key。全库现状：2 个 ready/current 版本、426 个 chunk 且 426 个均有 1024 维真实向量。

## 4 测试结果与用例口径

- **已执行**：60 个单元测试（`tests/test_gate1_logic.py` 22 项 + `tests/test_gate1_fixes.py` 31 项 + `tests/test_gate1_followup.py` 7 项），unittest 与 pytest 双跑一致；真实 PostgreSQL 迁移与约束正反验证；真实模型 probe；真实离线导入幂等复跑；真实 evidence 采集。
- **新增能捕获本轮问题的测试**（`tests/test_gate1_followup.py`）：`TestDotenvLoader` 3 项、`TestMigration0002` 4 项；另有非 `test_*.py` 的真实库验证脚本 `tests/verify_0002_real_db.py`（显式运行，探针行整体回滚）。
- **未执行**：`RAG_TEST_PLAN.md` 的 **36 个完整 T 用例仍全部「未执行」**。没有 `/chat` 生成、向量检索 Top K、引用编号落库、回答正确性、引用支持度、命中率或任何评估指标；不把 60 个单元测试通过或导入证据写成 T 用例通过。
- **红线遵守**：生产代码没有假向量、假 Provider；单元测试中的 MockTransport / FakeConnection 只断言控制流，fixture 数字从不写入 pgvector；没有伪造答案、来源或评估结果。

## 5 修改文件清单（本轮）

- 新增：`backend/app/dotenv.py`、`backend/alembic/versions/0002_import_idempotency_key.py`、`tests/test_gate1_followup.py`、`tests/verify_0002_real_db.py`、`logs/gate1_probe_real.log`、`logs/gate1_0002_upgrade.log`、`logs/gate1_0002_verify.log`、`logs/gate1_import_idempotency.log`、`logs/gate1_evidence.json`、`logs/gate1_evidence.log`。
- 修改：`backend/app/cli.py`（`main()` 加载 `.env`、`probe` 输出 `dotenv` 段）、`backend/alembic/env.py`（迁移直接读 `.env`）、`ARCHITECTURE.md`（§2/§2.1 六列幂等键与 0002 说明）、`RAG_TEST_PLAN.md`（状态口径、§2 实际满足度、§6 判定规则、§8 标为历史、新增 §9 真实记录）、`PROGRESS.md`（本文件）。
- 重生成：`logs/compile.log`、`logs/gate1_tests.log`、`logs/gate1_pytest.log`、`logs/gate1_migration_offline.sql`、`logs/gate1_migration_offline.err`、`logs/gate1_diff.patch`、`logs/gate1_diff_stat.txt`。
- **未改动**：`backend/alembic/versions/0001_initial.py`（真实库已执行）、`backend/app/ingest/importer.py`（六列查询本来就是正确口径，本轮改的是 DB 约束）。
- **未做**：学生端页面、`/chat` 生成、混合检索/重排序、评估提升、任何第 2 关工作。

## 6 未解决问题与下一步（本关不启动第 2 关）

1. `docker`/`psql` 命令不可用：Compose 四服务与 `migrate` job 未在容器环境验证；当前真实库是本机 PostgreSQL 16 + pgvector。
2. 生成侧 Provider/模型/凭据未提供，`GENERATION_PROVIDER/GENERATION_MODEL` 未配置；第 2 关的 `/chat`、检索与引用链路尚不能运行。
3. 36 个 T 用例与 50 道评估题标注、人工确认项仍未执行；T32 多 worker 租约并发、触发器在 `ON CONFLICT DO UPDATE` 下的行为、扫描件/空白 TXT/注入 fixture/同维度第二模型等边界资料仍待实测。
4. `api` 为标准库 `/healthz` 占位、`web` 为静态占位；第 2/3 关必须替换为 FastAPI + Vue 3，不保留两套 API 技术栈。
5. 等待独立评审；本轮只提交第 1 关复审，评审通过后才考虑第 2 关。

## 7 提交给第 1 关复审的材料

- 源码 diff：`logs/gate1_diff.patch`（摘要 `logs/gate1_diff_stat.txt`）
- 真实日志：`logs/gate1_probe_real.log`、`logs/gate1_0002_upgrade.log`、`logs/gate1_0002_verify.log`、`logs/gate1_import_idempotency.log`、`logs/gate1_evidence.json`、`logs/gate1_tests.log`（60 OK）、`logs/gate1_pytest.log`（60 passed）、`logs/gate1_migration_offline.sql`、`logs/compile.log`
- 文档：`PROGRESS.md`、`RAG_TEST_PLAN.md` §9、`ARCHITECTURE.md` §2/§2.1、`RUNBOOK_GATE1.md`
- 已扫描 diff 与日志，无 API Key / Bearer 值；`.env` 被 `.gitignore` 忽略。

## 8 第 2 关：最小可验证 RAG 闭环（2026-12-24）

**范围**：只做生成侧配置、真实 Chat Completions Provider、检索→生成→引用落库的最小闭环与维护者 CLI 实跑。**没有学生端页面、没有 HTTP API、没有反馈接口、没有评估集/命中率/正确性评估，未进入第 3 关。**

### 8.1 模型名不一致的处理（真实连通性确认）

用户描述"已确认可用 `qwen3.8-flash`"，第 3 步又写"交给 `qwen3.7-plus`"。未猜测：用同一账号/同一 Base URL 对两个名字各做一次真实 `/chat/completions` 调用（`logs/gate2_model_connectivity.log`），两者均 HTTP 200 且响应 `model` 与请求一致。因此 `.env` 的 `GENERATION_MODEL=qwen3.8-flash`（用户确认值），并把模型做成配置化 + CLI `--model` 覆盖，另用 `qwen3.7-plus` 跑同一问留真实记录。

### 8.2 生成侧配置项（按现有架构 §4.3/§5.2/§7 定义）

`.env` 新增（**值不打印、不提交，`.env` 被忽略**）：`GENERATION_PROVIDER=openai_compatible`、`GENERATION_BASE_URL`（复用百炼 Base URL）、`GENERATION_BASE_URL_ID=aliyun-bailian-beijing`、`GENERATION_MODEL`、`GENERATION_MODEL_VERSION`、`GENERATION_API_KEY`（直接复用现有百炼 Key）、`GENERATION_MAX_TOKENS=800`、`GENERATION_TEMPERATURE=0`、`GENERATION_MAX_RETRIES=2`、`PROMPT_VERSION=grounded-v1`、`RECENT_MESSAGES=6`、`MAX_QUESTION_CHARS=2000`；复用既有 `GENERATION_TIMEOUT_SECONDS=90`、`TURN_LEASE_TTL_SECONDS=120`、`TOP_K=5`。`.env.example` 同步给出同名占位键（`GENERATION_API_KEY=` 为空）。`Settings.validate_generation_contract()` 缺配置即报阻塞，绝不回退假模型。

### 8.3 代码修改

- 新增 `backend/app/providers/generation.py`：`GenerationProvider` 抽象 + `OpenAICompatibleChatProvider`（真实 `/chat/completions`；响应 `model` 身份校验、观测身份不符 `GENERATION_MODEL_MISMATCH` 硬拒绝且不重试、空 content 不当作答案、重试仅限网络层、硬超时）。`registry.build_generation_provider()` 按 `GENERATION_PROVIDER` 选择。
- 新增 `backend/app/rag/retriever.py`：§4.4 冻结 SQL 的精确余弦 `<=>` Top K=5，父链课程隔离、`is_current+ready`、版本与行级 `embedding_space_id` 双校验、`vector_dims` 一致。
- 新增 `backend/app/rag/prompt.py`：§5.2 System 冻结条款 0–6（含提示注入防线），片段以 `<<<CHUNK_n_BEGIN/END>>>` 编号数据块置于 User 通道，与指令通道分离。
- 新增 `backend/app/rag/citations.py`：解析 `[n]`、剔除无效编号并从正文清除悬空文本、按出现顺序去重映射。
- 新增 `backend/app/rag/chat.py`：轮次/成对消息（§2.6 插入顺序）、所有权确认写回、`message_sources` 快照、`retrieval_snapshot`/`latency_ms` 落库；`completed`/`insufficient_evidence`/`needs_clarification`/`failed` 与固定文案；终态重放与 409；多轮改写仅在同一对话有历史时调用真实模型。
- 修改 `backend/app/config.py`（生成侧字段与契约/身份校验）、`backend/app/providers/registry.py`、`backend/app/cli.py`（新增 `chat-probe` / `ask` / `chat-evidence`）、`.env.example`。
- 新增 `tests/test_gate2_chat.py`（11 项：配置阻塞、响应身份、重试只覆盖网络层、引用剔除、提示注入隔离、检索 SQL 契约）。

### 8.4 真实运行结果（无临时覆盖变量）

| 命令 | 结果 | 日志 |
| --- | --- | --- |
| `PYTHONPATH=backend python -m app.cli chat-probe` | exit 0，`ok=true`，`qwen3.8-flash` 响应身份一致、1446.82ms、回答"可用" | `logs/gate2_chat_probe.log` |
| `PYTHONPATH=backend python -m app.cli ask --course DS2026 --question "中序遍历是什么？" --client-request-id gate2-q1-final` | **completed**，真实答案带 `[1][5][3][4]`；Top5 chunk `171/170/292/185/172`，页码 `137-138/136-137/247-248/150-151/138-139`，距离 `0.3404…0.3748`；4 条 `message_sources` | `logs/gate2_ask_inorder_final.log` |
| `… --question "请给出表面码量子纠错的阈值定理证明，以及超导量子芯片的具体退相干时间实验参数" --client-request-id gate2-q2` | 真实模型输出 `INSUFFICIENT_EVIDENCE` → **insufficient_evidence**，固定文案、`sources=[]`；Top5 仍返回 5 条（距离 `0.5974…0.6188`，未启用相似度阈值） | `logs/gate2_ask_no_answer.log` |
| `… --client-request-id gate2-q1-qwen37plus --model qwen3.7-plus` | **completed**，`qwen3.7-plus` 真实答案，同一 Top5、同样 4 条有效引用 | `logs/gate2_ask_qwen37plus.log` |
| 同对话同 ID 重放 + `chat-evidence --message 4` | `replayed=true`、`message_id=4` 不调模型；DB 回读 `status/turn_status=completed`、`prompt_version=grounded-v1`、5 条检索快照、4 条引用快照与耗时 | `logs/gate2_replay_and_db_readback.log` |
| `python -m unittest discover -s tests -p "test_*.py" -v` / `python -m pytest -q tests` | **71 tests OK / 71 passed** | `logs/gate2_tests.log`、`logs/gate2_pytest.log` |
| 汇总证据 | 真实答案、Top5、页码、引用映射、模型身份、耗时、重放与 DB 回读 | `logs/gate2_qa_evidence.json` |

### 8.5 未解决 / 不在本轮范围

1. `qwen3.8-flash` 与 `qwen3.7-plus` 的名字冲突已用真实连通性测试确认两者均可用；默认取用户确认值，需评审确认最终冻结哪一个。
2. 尚无学生端页面、FastAPI 接口、登录/归属校验、`GET /sources/{id}`、`POST /feedback`；引用目前只能经 `chat-evidence` 回读，不能点击打开 PDF 页。
3. `RAG_TEST_PLAN.md` 的 36 个完整 T 用例仍全部「未执行」：本轮只覆盖 T01/T27 等用例的**部分**离线证据，未做人工核对、引用支持度、命中率、正确性或任何评估指标；无伪造结果。
4. 未验证：多 worker 并发、T32 租约实测、T28 注入 fixture 的真实模型行为、T36 接近租约上限的 `/chat` 场景（尚无 HTTP `/chat`）。

## 9 第 2 关复审修复 + 正式 FastAPI 后端（2026-12-24，提交复审）

**范围**：只修《GATE2_评审意见.md》点名的 P0-A/B/C、顺序/错误分类/隐式建号，补真实多轮与近范围拒答，再做 §6 的正式 FastAPI 后端与真实 HTTP 端到端证据。**没有学生端页面、没有进入第 3 关、没有 Hit@5/正确性/引用支持度等评估指标。** 按评审结论冻结 `GENERATION_MODEL=qwen3.8-flash` 为默认，`qwen3.7-plus` 保留为 CLI `--model` 可选（`logs/gate2_ask_qwen37plus.log`）。

### 9.1 逐项修复与能捕获问题的测试

| 评审项 | 修复 | 测试（均在 `tests/test_gate2_review_fixes.py`） |
| --- | --- | --- |
| P0-A 查询向量身份绕过 | `ask()` 在检索前要求 `embedded.identity_verified`，否则仅 `EMBEDDING_ALLOW_UNVERIFIED_IDENTITY=true` 显式 opt-in 才继续；拒绝时抛 `MODEL_IDENTITY_UNVERIFIED`（`config` 类），与 worker 口径一致 | 3 项：未验证身份 `retrieve` 调用 0 次且写 failed；opt-in 才允许检索；源码/worker 口径一致性 |
| P0-B turn 租约无续租 | 新增 `TurnLease`：daemon 线程每 `TURN_LEASE_RENEW_INTERVAL_SECONDS` 执行带 `owner+status='pending'+lease_until>now()` 的续租，rewrite/embedding/retrieval/generation/finalize 前后同步 `check()`；`make_interval(secs=>:ttl)` 参数化；`Settings.worst_case_generation_seconds()` 证明最坏重试耗时（(retries+1)×90s + 退避 + Embedding 超时）> 120s，单租约不可能覆盖 | 6 项：最坏耗时护栏、续租 SQL 条件、慢生成（sleep 1.2s + 1s 心跳）、真实 `generate()` 两次网络重试+退避仍持有租约、心跳丢失后零写入、`check()` 影响 0 行即 LeaseLost |
| P0-C `_fail()` 先改 assistant | `_fail()` 先 `UPDATE chat_turns SET updated_at=now() WHERE owner+status+lease_until` 确认所有权，0 行即 `raise LeaseLost` 让 `engine.begin()` 整事务回滚；之后才改 assistant，最终 turn UPDATE 也带所有权条件 | 3 项：无所有权时无任何 messages 写入且 `rolled_back=1`、有所有权时顺序正确、`_finalize` 同样先确认 |
| 重放 sources 顺序 | `_sources()` 从已保存 answer 的 `[n]` 首次出现顺序排序（未知索引追加在 `citation_index` 序），与 `_finalize` 的 `valid` 顺序一致；无新增迁移 | `_finalize` 与 `_replay` 输出逐字段相等；旧行为 `[1,3,4,5]` 被断言排除 |
| 错误分类偏粗 | `classify_error(exc, stage)` 按标记/阶段输出具体码 + `config|provider|lease|internal` 类别；`chat_http_status()` 映射 503/502/409/400/422 | 9 组分类 + `ask()` 把 Embedding 失败映射为 `EMBEDDING_FAILED`（不再一律 `GENERATION_FAILED`）；`tests/test_gate2_api.py` 的 11 项覆盖矩阵/JWT/错误体 |
| 隐式创建学生账号 | 删除 `_bootstrap` 的 `INSERT INTO students`，账号必须由 `create-student` 预置；API 路径从已验证 JWT 传 `student_id`，不查 username | 源码断言 + API 路径不出现 `FROM students WHERE username` |

### 9.2 真实多轮追问与近范围无答案问题

| 命令（真实 `.env`，无临时覆盖） | 真实结果 | 日志 |
| --- | --- | --- |
| `ask --course DS2026 --question "中序遍历是什么？" --client-request-id gate2-multi-q1` | `completed`，会话 6，`rewrite_mode=no_history_noop`，引用首次出现顺序 `[1,3,5,4]`，`lease_renewals=10` | `logs/gate2_multi_q1.log` |
| `ask --conversation-id 6 --question "举一个三节点的例子" --client-request-id gate2-multi-q2` | **`rewrite_mode=model_rewrite`**，真实改写为"请举一个三节点二叉树的中序遍历例子。"；Top5 变为 chunk 171/185/169/173/184（距离 0.2839…0.3174），`completed`，引用 `[1,2]`，答案含"辅助理解示例，不是课件原文"标注；`lease_renewals=10` | `logs/gate2_multi_q2.log` |
| 新问题在**新建对话**再问"举一个三节点的例子" | `rewrite_mode=no_history_noop`、`retrieval_question` 为原问、Top5 完全不同（214/167/166/182/175），证明历史不继承 | `logs/gate2_fresh_conversation.log` |
| `ask --question "这门课期末考试的题型、分值分布和补考安排是什么？" --client-request-id gate2-near-scope-no-answer` | 真实模型输出 `INSUFFICIENT_EVIDENCE` → `insufficient_evidence` + 固定文案 + `sources=[]`；Top5 距离 0.5585…0.5753（比量子纠错问题更接近课程范围） | `logs/gate2_near_scope_no_answer.log` |
| 同对话同 ID 重放 `gate2-multi-q1` | `replayed=true`，`message_id`/`turn_id`/answer 一致，`sources` 首次与重放均为 `[(1,17),(3,18),(5,19),(4,20)]` | `logs/gate2_replay_source_order.log` |

### 9.3 正式 FastAPI 后端

新增 `backend/app/api/`：`main.py`（FastAPI + 统一异常处理）、`state.py`（惰性 settings/engine）、`auth.py`（stdlib HS256 JWT + HttpOnly/SameSite=Lax Cookie，Argon2 校验预置账号）、`errors.py`（§6.4 状态码矩阵、错误体、严格成功体）、`schemas.py`（Pydantic v2）、`routes.py`。实现 `/auth/login|logout|me`、`/courses`、`/courses/{id}/documents`、`/conversations`（POST/GET）、`/conversations/{id}`（按 turn_id 成对装配、不重新检索）、`/chat`、`/sources/{id}`（原文快照 + 真实页码 + `pdf_url` + "来源不可用"降级）、`/sources/{id}/file`（受控同源 PDF 子资源，按引用自己版本的 `storage_path`）、`/feedback`（归属校验 + upsert）、`/healthz`。`student_id` 只从 token 派生，跨学生一律 404。Compose `api` 与 Dockerfile CMD 改为 uvicorn；`backend/requirements.txt` 加 `fastapi`/`uvicorn`；`.env` 加 `JWT_SECRET`/`JWT_TTL_SECONDS`/`COOKIE_SECURE`（随机值，未打印、未提交）。

### 9.4 真实 HTTP 端到端证据

启动 `PYTHONPATH=backend python -m uvicorn app.api.main:app --host 127.0.0.1 --port 8000 --log-level warning`，用 `tests/http_e2e_gate2.py` 对真实服务、真实 PostgreSQL/pgvector、真实 `text-embedding-v4` 与 `qwen3.8-flash` 跑了 **62 条记录 / 30 项断言，全部通过**（`logs/gate2_http_e2e.log`、汇总 `logs/gate2_http_evidence.json`）：

- 登录：错误密码 401、正确密码 200 且 `Set-Cookie` 为 `HttpOnly`、`SameSite=Lax`、`Path=/`；`/auth/me` 从 token 得 `student_id=1`；登出后 401。
- `/chat` "中序遍历是什么？"：200 `completed`，11.24s，真实答案带 `[1][5][3][4]`，sources 顺序 `[1,5,3,4]`（`source_id=26/27/28/29`）；同 `client_request_id` 重放 **逐字段与首次完全一致**。
- `GET /sources/26`：200，页码 `137–138`、真实片段原文、`pdf_page=137`、`pdf_url=/sources/26/file#page=137`；`GET /sources/26/file` 返回 `application/pdf`、16,176,086 字节、`%PDF-` 头，引用可点击看到原文与 PDF 页码。
- 同对话追问与"期末考试的题型、分值分布和补考安排"：200 `insufficient_evidence` + 固定文案 + `sources=[]`（**真实模型结果，未美化**；CLI 同对话追问那次是 `completed`，见 §9.2，两者输入/检索结果不同）。
- 归属：第二个预置学生 `gate2_other` 对会话/来源/受控 PDF/反馈 **4 项全部 404**。
- 参数与并发：空问题 422、2001 字问题 400 `QUESTION_TOO_LONG`、课程不匹配 404、非法 `feedback.type` 400；两个并发同 ID 请求得到 **`200 + 409 turn_in_progress`**，同一 `message_id=26`，无重复生成。
- `GET /conversations/{id}` 返回 2 个完整轮次与各自引用快照；`/feedback` helpful→unresolved upsert 成功。

### 9.5 实际运行的命令与完整测试

| 命令 | 结果 |
| --- | --- |
| `python -m compileall -q backend tests` | exit 0 |
| `python -m unittest discover -s tests -p "test_*.py" -v` | **98 tests OK**（`logs/gate2_tests.log`） |
| `python -m pytest -q tests` | **98 passed, 20 subtests passed**（`logs/gate2_pytest.log`） |
| `python -m app.cli create-student --username gate2_demo|gate2_other --password=<.env 中预置值>` | 两个账号预置成功（`logs/gate2_provision_students.log`，密码未打印） |
| `PYTHONPATH=backend python tests/http_e2e_gate2.py` | exit 0，62 条真实 HTTP 记录、30 项断言全过 |
| `PYTHONPATH=backend python -m app.cli chat-probe` | 历史最小闭环连通性记录 `logs/gate2_chat_probe.log`（本轮未重跑） |

新增/修改文件：`backend/app/rag/chat.py`（重写）、`backend/app/config.py`、`tests/test_gate2_review_fixes.py`（16 项）、`tests/test_gate2_api.py`（11 项）、`tests/http_e2e_gate2.py`、`backend/app/api/*`、`backend/requirements.txt`、`docker-compose.yml`、`docker/backend.Dockerfile`、`.env.example`、`ARCHITECTURE.md`、`PROGRESS.md`、`RAG_TEST_PLAN.md`；`logs/gate2_*.log|json` 为真实执行记录。

### 9.6 未解决问题（不扩大解释）

1. `RAG_TEST_PLAN.md` 的 **36 个完整 T 用例仍全部「未执行」**：本轮没有 Hit@5、正确性、引用支持度、人工确认签字等评估指标，98 个单元测试 + 62 条 HTTP 记录不是"用例通过"。
2. **T36（生成耗时接近 120s 租约上限）仍未实测**：已实现心跳续租并有慢请求/重试/并发 409 证据，但没有构造接近真实 TTL 的长请求；T28 注入 fixture、T32 多 worker 并发亦未执行。
3. 未做学生端页面（第 3 关）、未做 `/chat` 流式、混合检索、重排序或评估提升；`docker`/`psql` CLI 仍不可用，Compose 四服务的容器化启动未验证（真实服务是本机 uvicorn + 本机 PostgreSQL）。
4. HTTP 同对话追问"举一个三节点的例子"这次真实结果为 `insufficient_evidence`，与 CLI 那次 `completed` 不同；属于真实模型/检索差异，未修改答案、未筛选日志。**该差异已由 §10 查明原因并在真实 HTTP 上修复、复测，历史记录保留不改。**

---

## 10 第 2 关二次复审修复与真实 HTTP 复测（2026-12-24，提交二次复审）

**范围**：只修《GATE2_二次评审意见.md》点名的 P1-1…P1-4 与"其它应修"，重跑真实 HTTP 证据。**未做学生端页面、未进入第 3 关、未产生任何评估指标**；36 个完整 T 用例仍全部「未执行」。默认模型仍冻结 `qwen3.8-flash`；因修改生成提示词，`PROMPT_VERSION` 由 `grounded-v1` bump 为 `grounded-v2`（`.env` / `.env.example` / `config.py` / 文档同步）。

### 10.1 逐项修复与能捕获问题的测试

| 评审项 | 修复 | 测试 |
| --- | --- | --- |
| P1-1 追问误判 + 无 trace | `retriever.snapshot_dict()` 支持 trace 白名单；`chat.py::ask()` 用一份 `trace` 贯穿全过程，每个终态分支（含 `failed`）把 `original_question`、`retrieval_question`、`rewrite_mode`、Top5 候选与距离、`raw_model_answer`、`reason`、观测模型、`prompt_version`、`citation_valid`、`generation_usage`、`latency_ms`、`recorded_at` 落到 `messages.retrieval_snapshot`；`build_messages()` 把"学生原始追问"一起送入 User 通道，避免改写丢失"举例"意图；`SYSTEM_PROMPT` 条款 3 收窄拒答条件、条款 4 明确允许"辅助理解示例，不是课件原文" | `tests/test_gate2_second_review.py` 5 项：prompt 条款、原始追问进生成上下文、snapshot 字段与白名单、成功路径真实落库 trace、生成失败路径部分 trace |
| P1-2 `updated_at` | `_bootstrap()` 新建 turn 时 `UPDATE conversations SET updated_at=now() WHERE id=:i AND student_id=:s`；新增 `_touch_conversation()` 在 `_finalize()`/`_fail()` 完成时按 turn owner 更新；replay / 409 路径不更新；列表仍 `ORDER BY updated_at DESC, id DESC` | 2 项单测（新 turn + 终态都更新、SQL 带 owner；真实 replay 不更新）+ 真实 HTTP 断言 |
| P1-3 反馈回读 | `GET /conversations/{id}` 的 messages 查询改为 `LEFT JOIN feedback f ON f.message_id=m.id AND f.student_id=:current`，每条 assistant 消息返回 `feedback_type`（无则 `null`），turns 装配同样带上 | 2 项契约单测（回显 unresolved、跨学生 404）+ 真实 HTTP「提交 → 登出重新登录 → 刷新」断言 |
| P1-4 TXT 的假 PDF 链接 | `routes.get_source()` 把 `source_available`/`source_format` 与 `pdf_available`/`pdf_page`/`pdf_url` 分开；仅 `.pdf` 且有真实物理页码才给 `pdf_url`；TXT `ok=true` 且 snippet 正常 | 4 项契约单测（TXT、PDF、PDF 无页码、文件缺失）+ 真实导入 TXT 并真实 HTTP 引用链路 |
| 其它应修 | `main.py` 恢复 `/docs`、`/redoc`、`/openapi.json`；guard 失败改用 `guard.code`（`DB_UNAVAILABLE` 不再误报 `EMBEDDING_SPACE_MISMATCH`），`errors.CONFIG_CODES` 加 `DB_UNAVAILABLE` → 503；`tests/http_e2e_gate2.py` 把"仅 200"的弱断言全部换成业务结果断言 | 3 项单测（docs 路径齐全、guard 分类与 503、prompt 版本 bump）+ E2E 60 项断言 |

### 10.2 P1-1 原因查明（真实库 + 真实 HTTP 记录）

`tests/gate2_followup_diagnosis.py` 只读比对真实库与 HTTP 记录，输出 `logs/gate2_followup_diagnosis.json`：

- 失败的旧 HTTP turn（`message_id=22`，`prompt_version=grounded-v1`）落库快照显示 **Top5 为 171/185/173/175/169**，其中 171 是中序遍历定义、185 是二叉搜索树中序升序性质；`latency_ms` 有 `generation_ms=6341.76`，说明真实调用了生成模型。**不是检索失败、不是空候选，也不是 lease/DB 故障**（CLI 同类输入当时 `completed`，Top5 也是 171/185 开头）。
- 原因：`grounded-v1` 条款 3「片段不足以回答时只输出 INSUFFICIENT_EVIDENCE」+ 条款 4 只说"自行生成的例子必须标注"，没有明确允许在**已有定义/规则片段**基础上生成示例；模型把"课件没有现成三节点例子"判成资料不足，输出 `INSUFFICIENT_EVIDENCE`（或无可核对引用的文本），后端按 §5.4 固定文案降级。旧快照只有 candidates，没有 rewrite 文本和模型原始输出，因此当时无法直接区分生成误判与检索波动——这正是本轮补 trace 的原因。
- 修复后 `grounded-v2` 的 **7 次真实追问（两轮 E2E 共 6 次 HTTP + 1 次 CLI）全部 `completed`**（诊断 `counts`: total=10、with_trace=7、completed=9、insufficient_evidence=1 全是旧 v1 那次）；落库 `reason=answered_with_valid_citations`，`rewrite_mode=model_rewrite`，rewrite 文本稳定为"请举一个包含三个节点的二叉树（中序）遍历的例子"一类，Top5 稳定以 171/185/170/184 开头，`raw_model_answer` 均含"辅助理解示例，不是课件原文"；最新一轮 HTTP `client_request_id` 与 DB trace 一一对应（3/3 匹配）。

### 10.3 真实 TXT 链路

真实导入 `data/ingest/course_qa_citation_notes.txt`（`import` 注册 `version_id=6`，`worker` 真实解析切分并用 `text-embedding-v4` 写 2 个 1024 维向量；`logs/gate2_txt_import.log`、`logs/gate2_txt_worker.log`；`status` 显示 `ready/current`）。真实 HTTP 提问「TXT 资料能跳转到 PDF 的某一页吗？」→ `completed`，引用 `source_id=43` / `course_qa_citation_notes.txt`；`GET /sources/43` 返回 `source_available=true`、原文片段、`pdf_available=false`、`pdf_url=null`、`pdf_page=null`、`page_start=null`；`GET /sources/43/file` 为受控 404。PDF 来源（如 `source_id=38`）仍返回 `pdf_page` 与 `#page=` 链接、可读 `application/pdf`。

### 10.4 真实 HTTP 复测（qwen3.8-flash，真实 uvicorn + 真实 PostgreSQL）

`tests/http_e2e_gate2.py` 对 `http://127.0.0.1:8000` 重跑：**113 条记录 / 60 项断言全部通过**（`logs/gate2_http_e2e.log`、`logs/gate2_http_evidence.json`）：

- 同对话追问「举一个三节点的例子」：`status=completed`、`sources` 非空且含 `source_id`/`chunk_id`、答案带 `[1]` 与标注示例；另有 2 组独立会话的 q1→q2 稳定性运行，3/3 `completed`（`followup_runs` 完整保存答案/引用/耗时；前后两轮 E2E 合计 6/6），**不再只断言 HTTP 200**。
- `updated_at`：追问前 `08:11:36.070181Z`，追问后 `08:11:59.845902Z`（增大）；列表顺序由 `[13,12,11,…]` 变为 `[12,13,11,…]`，被继续的会话回到首位。
- 反馈：`message_id=32` helpful→unresolved upsert，提交后与**重新登录**后历史接口 assistant 消息均为 `unresolved`；学生 B 对会话/来源/PDF/反馈/TXT 来源 5 项全部 404，B 的会话列表不含 A 的对话。
- 接口文档：`/openapi.json` 列出 12 条冻结路由，`/docs` 200。
- 其余强断言：q1 `completed` 且带 `[1]`、同 ID 重放逐字段一致、PDF 页码与 `pdf_url` 一致且 PDF 体 >1000 字节、近范围无答案固定文案、参数错误具体 code、并发同 ID `200+409` 且同一 `message_id`、登出后 401。

### 10.5 命令与结果

| 命令 | 结果 |
| --- | --- |
| `python -m compileall -q backend tests` | exit 0 |
| `python -m unittest discover -s tests -p "test_*.py"` | **114 tests OK**（原 98 + 新增 16） |
| `python -m pytest -q tests` | 全量通过（含 20 subtests） |
| `python tests/http_e2e_gate2.py` | exit 0，113 条真实 HTTP 记录 / 60 项断言 |
| `python tests/gate2_followup_diagnosis.py` | 10 个真实追问 turn：3 个无 trace（v1，含 1 次旧失败）、7 个有 trace（v2，全 completed） |
| 密钥扫描 | 交付文件无 API Key / JWT / 密码，`.env` 不在 diff |

### 10.6 仍未解决（不扩大解释）

1. 36 个完整 T 用例仍全部「未执行」：无 Hit@5、正确性、引用支持度、人工确认；单测与 HTTP 记录不等于评估通过。
2. T36 接近 120s 租约上限、T28 注入 fixture、T32 多 worker 并发仍未实测；`docker`/`psql` CLI 不可用，Compose 容器化启动未验证（真实服务为本机 uvicorn + 本机 PostgreSQL）。
3. 追问稳定性以两轮 E2E 的 6 次真实 HTTP + 1 次 CLI 为证，样本有限；模型供应商仍可能波动，trace 已能区分"检索/改写不稳"与"生成误判"，但不宣称统计意义上的稳定性。
4. 未做学生端页面、未进入第 3 关。

---

## 11 第 3 关：Vue 3 + Vite + TypeScript 学生端页面（2026-12-24，本地真实浏览器验证）

**范围**：第 2 关二次复审 PASS 后进入第 3 关。仅新增 `web/` 前端与容器构建文件，**未修改任何已验证的 RAG 核心逻辑、后端路由或数据库迁移**；未添加教师端、上传页、PPT/习题/统计/OCR/混合检索等 V1 外功能。前端全部通过同源 `/api` 代理调用现有真实 FastAPI 后端。

### 11.1 交付结构与代理配置

| 文件 | 作用 |
| --- | --- |
| `web/package.json`、`package-lock.json`、`vite.config.ts`、`tsconfig.json`、`index.html` | Vue 3 + Vite 6 + TS 严格模式骨架；`vue-tsc --noEmit && vite build` |
| `web/.env.example` | `VITE_API_BASE=/api`、`VITE_PROXY_TARGET=http://127.0.0.1:8000`、`VITE_DEMO_USERNAME=gate2_demo`；**不含密码** |
| `web/src/api/{client,types,retry}.ts` | 统一 `credentials:'include'` 请求、`ApiFailure`、中文错误映射、`client_request_id` 重试状态（sessionStorage，仅存 rid 与问题文本） |
| `web/src/{router.ts,stores/session.ts,App.vue,main.ts}` | 路由守卫、`/auth/me` 会话、全局 401 跳登录、登出 |
| `web/src/views/{LoginView,CoursesView,ChatView}.vue` | 登录、课程页、问答页 |
| `web/src/components/{AnswerText,SourcePanel,FeedbackBar}.vue` | 正文内可点击 `[n]`、来源面板、反馈条 |
| `web/src/styles.css` | 学生端样式（固定视口 + 内部滚动，避免历史列表撑高整页） |
| `web/nginx.conf`、`docker/web.Dockerfile`、`docker-compose.yml` 注释 | 容器构建用 nginx 同源 `/api/ → api:8000/` 代理；**docker CLI 不可用，此容器路径未验证** |

开发代理：`vite.config.ts` 把 `/api` 重写到 `VITE_PROXY_TARGET`（默认 `http://127.0.0.1:8000`），浏览器只访问同源，HttpOnly Cookie 不跨域；`VITE_API_BASE` 可配置化。`npm run dev` 监听 `http://127.0.0.1:5173`，后端 `python -m uvicorn app.api.main:app --host 127.0.0.1 --port 8000`。

### 11.2 功能对照

- 登录/登出：仅预填预置账号 `gate2_demo`，密码 `type=password` 本地内存读取，不写日志、不回显、不进 URL/localStorage、不进前端配置；`/auth/me` 守卫 + 全局 401 处理跳登录。
- 课程页：`GET /courses` 与每门课的 `GET /courses/{id}/documents` 展示可访问课程、真实资料清单（含版本）与解析限制说明；点击卡片进入 `/chat/:courseId`。
- 问答页：左侧 `GET /conversations`（按当前课程过滤）与「新建对话」（`POST /conversations`）；用户问题/助手回答、生成中/资料不足/失败可重试状态；输入框禁空提交、超长中文提示（`MAX_QUESTION_CHARS=2000`）、提交中禁用重复点击。
- 引用：`AnswerText.vue` 把回答正文中的 `[n]` 渲染为按钮（不是只在底部列表），点击调用 `GET /sources/{source_id}`；面板显示文件名、版本、页码、chunk 编号、原文片段与解析限制；仅 `pdf_available` 时显示「打开 PDF 第 N 页」并内嵌预览，TXT 显示「无物理页码（TXT）」且无 PDF 按钮。
- 反馈：有帮助/未解决/引用不准确 → `POST /feedback`，随后重新拉 `GET /conversations/{id}` 读回 `feedback_type`，刷新/重新登录仍回显。
- 错误：401 全局跳登录；404/409/422/502/503（及 400）中文提示映射；失败保留问题，并用**同一 `client_request_id`** 重试（后端 `_bootstrap` 会接管 failed/stale turn）。

### 11.3 真实浏览器流程与结果

本机 Chrome（`playwright-core` 驱动 `C:/Program Files/Google/Chrome/Application/chrome.exe`，headful 真实窗口）+ 真实 Vite/uvicorn/PostgreSQL/pgvector/`text-embedding-v4`/`qwen3.8-flash`。脚本 `web/tests/browser_e2e_gate3.mjs`，证据 `logs/gate3_browser_e2e.log`、`logs/gate3_browser_evidence.json`，截图目录 `logs/gate3_screenshots/`。

| 命令 | 结果 |
| --- | --- |
| `cd web && npm run build` | `vue-tsc --noEmit` + `vite build` exit 0 |
| `cd web && node tests/browser_e2e_gate3.mjs` | **exit 0，64 条记录 / 32 项断言全部通过**，15 张真实页面截图 |
| `python -m compileall -q backend tests` | exit 0（未改后端） |
| `python -m unittest discover -s tests -p "test_*.py"` | **114 tests OK** |
| `python -m pytest -q tests` | **114 passed + 20 subtests** |

流程实际记录：未登录 → `/login` → 登录 → 课程页（DS2026、3 份资料、解析限制）→ 点课程进 `/chat/1` → 新建对话 → 空白/超长输入校验 → 问「中序遍历是什么？」→ `已回答`、正文 7 个可点击 `[n]` → 点 `[1]` 打开来源面板（`source_id=97`、`data_structures_hello_algo.pdf` v1、物理页 137–138、chunk #171、808 字片段）→ 打开 PDF 对应页（`.../api/sources/97/file#page=137`，HTTP 200、`application/pdf`、16,176,086 字节、Chrome 阅读器显示 `137 / 348`）→ 再问「举一个三节点的例子」→ `completed`、落库 3 条 sources、答案含「辅助理解示例，不是课件原文」→ 提交「有帮助」并读回 `helpful` → 刷新后两轮历史与反馈仍在 → 真实 TXT 引用（`source_id=64`）片段正常、`pdf_available=false`、`pdf_page=null`、`pdf_url=null`、无 PDF 按钮 → 401/404/409/422/502/503 中文映射检查 → 注入一次 503 验证「失败保留问题 + 同一 rid 重试」（两次 `web-7e0ce89e-…` 完全一致，重试后真实后端终态）→ 404 中文提示 → 登出后跳登录。

真实截图：`01_login.png`、`02_courses.png`、`03_chat_history.png`、`04_input_validation.png`、`05_generating.png`、`06_answer_q1.png`、`07_source_panel_pdf.png`、`08_pdf_page.png`、`09_followup_answer.png`、`10_feedback_selected.png`、`11_after_refresh.png`、`12_txt_source.png`、`12b_failed_keeps_question.png`、`13_404_chinese_error.png`、`14_logout_login.png`。本地访问地址：**http://127.0.0.1:5173/**（后端 http://127.0.0.1:8000/，接口文档 http://127.0.0.1:8000/docs）。

### 11.4 边界与未验证项

1. 浏览器 E2E 是**界面链路与契约证据，不是效果评估**：§3 的 36 个完整 T 用例仍全部「未执行」，无 Hit@5 / 正确性 / 引用支持度 / 人工确认，未伪造截图或评估数字；唯一注入的是一次 UI 503 错误以验证错误分支，成功回答均来自真实后端。
2. 桌面控制通道当时报告"外部按键占用/输入域隔离"，因此改用本机 Chrome 的浏览器驱动完成真实浏览器操作与截图；截图均为真实页面渲染，未做后期合成。
3. `docker` CLI 不可用：`web/nginx.conf` + 多阶段 `docker/web.Dockerfile` 的容器化同源代理**未实测**；已验证的是 Vite 开发代理与本机 uvicorn。
4. 未做公网部署，按要求以本地浏览器能看到完整效果为准。

---

## 11.5 第 3 关纯前端 UI / 阅读体验改版（2026-12-24，功能复审 PASS 后）

**范围**：仅改 `web/` 前端表现层与安全渲染；**未改 RAG 后端、API 语义、Prompt、迁移、引用逻辑，未进入第 4/5 关，未加 V1 外功能**。`.env.example` 只增加独立 E2E 账号占位键；后端 114 个测试无回归。

### 11.5.1 逐项修复

1. **Markdown 安全渲染**：新增 `web/src/utils/markdown.ts`（`markdown-it` 15，`html:false` → `DOMPurify` 3 标签/属性白名单 → 在 `DOMParser` 惰性文档里做 DOM 增强），`AnswerText.vue` 的 `v-html` 只接收消毒并增强后的 HTML，**不接收模型原始输出**。支持段落/粗体/斜体/标题/有序无序列表/表格/引用/行内代码/围栏代码块；代码块有等宽字体、浅底、`overflow-x:auto`、语言标签与「复制」按钮（点击后显示「已复制」）。
2. **`[n]` 在 Markdown 渲染后仍可点击**：仅遍历普通文本节点，祖先为 `code/pre/a/button` 的跳过；命中后插入 `<button class="cite-link" data-source-id="真实 message_sources.id">[n]</button>`，事件委托到 `.answer-text` 的 click，沿用既有 `openSource(sourceId, index)` → `GET /sources/{id}` 逻辑。代码块/行内代码里的 `[n]` 保持字面文本。
3. **现代 AI 问答界面**：全屏浅灰白、主阅读栏 `max-width:860px` 居中；248px 可折叠历史栏（今天/更早分组、hover 层次、active 柔和态）；用户消息右侧圆角气泡、助手左侧小头像 + 直接排在背景上的富文本（不再每条大卡片）；状态轻量 chip、生成中三点跳动；来源详情改为 420px 右侧滑出抽屉 + 可点击遮罩、PDF 预览默认收起且可展开/收起、主操作为「在新标签打开 PDF 第 N 页」；TXT 仍无 PDF 按钮。
4. **输入与响应式**：大圆角细边轻阴影输入区、圆形箭头发送按钮、textarea 自增高上限 160px、字数统计、Enter 发送 / Shift+Enter 换行、空值/超长/生成中禁用；`body` 去掉 `min-width:900px`，`@media (max-width:900px)` 历史栏抽屉化、顶栏精简、正文自适应无横向溢出。
5. **反馈视觉回显**：三项改为轻量 pill（👍/○/⚑），选中为实心填充 + `✓ 已记录：你的反馈「有帮助」`；截图前用 `scrollIntoViewIfNeeded()` 把选中 pill 滚到视口内并断言 boundingBox 在视口内。重新登录后改用**反馈条元素截图**，避免与刷新截图哈希相同。
6. **独立测试账号与干净展示数据**：新增 `gate3_ui_qa`（`GATE3_QA_USERNAME` / `GATE3_QA_PASSWORD` 仅本地 `.env`，不打印/不提交），所有浏览器 E2E 流量走该账号；清理 `gate2_demo` 的 26 条测试重复对话，连带删除 223 行关联数据（feedback 6 / message_sources 103 / messages 76 / chat_turns 38），**最终只保留 3 条不重复记录**：`中序遍历是什么？`、`这门课期末考试的题型…`、`TXT 资料能跳转到 PDF 的某一页吗？`（`logs/gate3_ui_demo_cleanup.log`）。E2E 末尾以只读登录校验展示账号仍为 3 条不同标题。
7. **功能保持**：登录/登出、课程与资料清单、历史与新建对话、引用面板与 PDF 定位、TXT 无 PDF 按钮、反馈回显、401/404/409/422/502/503 中文提示、失败保留问题并同 ID 重试全部保留；另修了 `/auth/me` 的 401 不应触发全局「会话过期」跳转，避免首次访问登录页出现误导性提示。

### 11.5.2 命令与真实浏览器结果

| 命令 | 结果 |
| --- | --- |
| `cd web && npm run build` | `vue-tsc --noEmit` + `vite build` exit 0 |
| `cd web && node tests/browser_e2e_gate3.mjs` | **exit 0，95 条记录 / 52 项断言全过，18 张真实截图且 SHA-256 全部互不相同** |
| `python -m compileall -q backend tests` | exit 0 |
| `python -m unittest discover -s tests -p "test_*.py"` | **114 OK** |
| `python -m pytest -q tests` | **114 passed + 20 subtests** |

证据：`logs/gate3_ui_evidence.json`、`logs/gate3_ui_e2e.log`、`logs/gate3_ui_run.log`、`logs/gate3_ui_screenshots/`、`logs/gate3_ui_diff.patch`（累计 177 文件 / +43972 行，密钥扫描 146 个文本文件无泄露、`.env` 不在 diff）；旧版 `logs/gate3_browser_evidence.json` 与 `logs/gate3_screenshots/` 保留为改版前历史证据。本地地址不变：**http://127.0.0.1:5173/**（后端 8000，`/docs` 12 条路由未变）。

关键实测：`markdown_render_check` strong/em/p/ol/table/blockquote/code-block/copy 各命中，`cites=1` 且 `sourceId=97`、`citesInCode=0`、`dangerousNodes=0`；q1 `已回答` 且 4 个段落、8 个正文引用、无 `**`/``` 原样输出；来源抽屉 420px + 遮罩、PDF `source_id=190` 第 137 页（16,176,086 字节 `%PDF`，Chrome 阅读器 `137 / 348`）；追问代码块 2 个 `<pre>` + 复制按钮；反馈 `helpful` 选中在视口内、刷新/重新登录回显；TXT `source_id=198`，`pdf_available=false`/`pdf_page=null`/`pdf_url=null`、片段 589 字、无 PDF 按钮；注入一次 503 后两次 rid 完全一致且重试真实 `已回答`；真实 401（清 Cookie）自动跳登录；窄屏 390px `bodyMinWidth=0px`、无横向溢出、历史栏抽屉可展开；宽屏 248px → 0 折叠；展示账号 3 条干净历史。

**截图完整性**：`09_followup_codeblock.png`、`10_feedback_selected.png`、`11_after_refresh.png` 三张哈希互不相同，且全部 18 张截图哈希唯一；反馈条另用元素截图 `11b_relogin_feedback.png` 单独呈现选中态。

### 11.5.3 边界（不扩大解释）

1. 仍是**界面链路/契约证据，不是效果评估**：36 个完整 T 用例仍全部「未执行」，无 Hit@5/正确性/引用支持度/人工确认，无伪造截图或评估数字。
2. 生成是真实模型，不保证每次都输出代码围栏：E2E 先用规定的「举一个三节点的例子」，若无代码块最多再追加 2 个**真实问题**（`followup_attempt` 逐条记录问题/状态/代码块数），本轮第 2 个真实追问产生 2 个代码块；未伪造任何回答。
3. 唯一注入仍是一次 UI 503 用于验证错误分支；成功回答、PDF、TXT、反馈均来自真实后端与真实库。
4. `docker`/`psql` CLI 不可用，nginx 容器同源代理路径仍未实测；未做公网部署。

---

## 11.6 第 4 关 RAG 差异化加固（2026-12-24，第 3 关 UI 复审 PASS 后）

**范围**：按《GATE3_UI复审通过与RAG差异测试计划.md》§4.1–4.3 做"无权威依据就拒答"的差异化加固。**未进入 50 题评估阶段、未继续改视觉、未改 API 语义 / 迁移 / chunker / 检索 / 引用逻辑 / 生成模型**（仍 `qwen3.8-flash`）。

### 11.6.1 grounded-v3

`PROMPT_VERSION` 由 `grounded-v2` bump 为 **`grounded-v3`**（`.env`、`.env.example`、`config.py` 默认值、`Settings.from_env()` 默认值与本文档同步；重启本机 uvicorn 后生效）。`backend/app/rag/prompt.py` 的 `SYSTEM_PROMPT` 现为 0–8 条：

1. 条款 3 明确分两类：A「按资料总结知识」可基于片段总结并注明"根据本次课程资料整理"；B「期末考试重点 / 复习范围 / 考试范围 / 老师要求 / 题型分值 / 必考或不考 / 会考哪些…」**必须有片段直接写明教师或课程发布（列出）的范围清单**才可回答，只复述该清单并带 `[n]`；标注为项目演示资料的本课程范围说明属于直接依据，但不得宣称是任课教师发布。
2. 条款 4 禁止从教材章节标题、篇章篇幅、出现频次、"重点回顾 / 学习建议 / 值得关注 / 本章小结"、常见考法、题型常识、学科常识、一般算法讲解推定范围；不得先声明"资料未直接给出"再继续列清单。
3. 条款 5：B 类无直接依据（或片段完全无相关定义/规则/性质/步骤）时**只输出单独一行 `INSUFFICIENT_EVIDENCE`**；后端沿用既有 `chat.py` 分支返回固定文案「当前课程资料不足以回答这个问题」、`sources=[]`、`reason=model_insufficient_evidence_marker`。
4. 条款 6 保留 v2 的合法举例能力（带 `[n]` 依据 + 明确标注"辅助理解示例，不是课件原文"），并注明不适用于 B 类；0/7/8 条注入防线、冲突并列、可核对口吻不变。

### 11.6.2 无复习范围时的真实回归（先补拒答，不先上传文档）

`tests/gate4_rag_regression.py --phase before` 在**真实 HTTP + 真实 pgvector + 真实 qwen3.8-flash** 上，对当时仍含重复节选/测试 TXT 的 DS2026 逐问逐会话：**「期末复习重点是什么？」「老师说的重点有哪些？」「哪些章节不考？」「考试范围是哪几章？」「期末会考哪些排序算法？」5/5 全部 `insufficient_evidence` + 固定文案 + `sources=[]`**，落库 `prompt_version=grounded-v3`、`raw_model_answer=INSUFFICIENT_EVIDENCE`、`reason=model_insufficient_evidence_marker`，未再出现"先承认没有清单又列一份复习关注点"。同时「中序遍历是什么？」与 v2 举例追问「举一个三节点的例子」均 `completed`，后者仍含"辅助理解示例，不是课件原文"。**62 条记录 / 46 项断言全过**（`logs/gate4_before_evidence.json`、`logs/gate4_before_run.log`）。

### 11.6.3 演示课程资料清理

新增维护者命令 `move-document`（`backend/app/cli.py`，只改 `documents.course_id`，**不删版本/chunks/引用快照**），并创建独立测试课程 `DS2026_TEST`（`create-course --open`）。把 `data_structures_ch1`（同一本《Hello 算法》的前 20 页节选）与 `course_qa_citation_notes.txt`（测试用系统引用说明）整体移入该测试课程；之后 **`DS2026` 的 ready/current 只剩 `data_structures_hello_algo.pdf` 完整版（399 chunks）**，不再是"完整版与节选同时当前有效"，也没有测试 TXT 污染。证据：`logs/gate4_cleanup.log`。HTTP E2E 与浏览器 E2E 的 TXT 引用链路相应改到 `DS2026_TEST` 执行（`tests/http_e2e_gate2.py`、`web/tests/browser_e2e_gate3.mjs`，仅测试脚本适配）。

### 11.6.4 3 页演示用复习范围 PDF

`tests/gate4_make_demo_pdf.py` 用 PyMuPDF + 本机中文 TTF 自行生成 `data/ingest/数据结构期末复习范围_演示用.pdf`（3 页**文字型**，50,940 字节，字体子集化）：每页明确写"本文档是课程知识库问答平台的项目演示资料，不是任课教师发布的真实考试范围"，第 3 页写明「本次需掌握的排序算法：冒泡排序、插入排序、快速排序。归并排序属于拓展阅读，不列入本次必考范围。」通过 `cli import --course DS2026` + `cli worker` 导入，`document_id=7`，**最终 `version_no=2` / `version_id=8` 为 `ready` + `is_current=true`，3 个 1024 维真实向量**，v1 已 `replaced`（`logs/gate4_import_final.log`）。

范围清单集中放在第 3 页后段，使冻结的 `para-char-v1`（800/120）切分自然产生 `chunk #433`（`page_start=3`、`page_end=3`）且**只有该 chunk 含清单句**，无需改 chunker 或页码语义；`/sources/{id}` 因此可给出 `pdf_page=3`。单测 `test_demo_pdf_scope_list_lives_on_a_real_page_3_chunk` 固化该契约。

### 11.6.5 真实 A/B 对照

| 阶段 | 提问 | 真实结果 |
| --- | --- | --- |
| A（无范围资料） | 期末复习重点是什么？ | `insufficient_evidence`、固定文案、`sources=[]`（见 §11.6.2） |
| B（加入演示 PDF） | 我们这门课期末需要掌握哪些排序算法？ | `completed`，唯一引用 `source_id=214` → 演示 PDF v2 `page_start=3`；回答只列冒泡/插入/快速排序、说明归并排序是拓展阅读、并标注是项目演示资料 |
| B 引用核对 | 点击 `[1]` / "在新标签打开 PDF 第 3 页" | `/sources/214` 返回 `pdf_available=true` / `pdf_page=3` / `pdf_url=/sources/214/file#page=3`；`/file` 200 + `%PDF-` + 50,940 字节；浏览器 popup URL 含 `#page=3` |
| B 无回归 | 题型/分值/补考安排；中序遍历；举一个三节点的例子；无范围课程同题 | 前者与 `DS2026_TEST` 同题均拒答，后两者均 `completed`（举例仍带标注） |

`--phase after`：**51 条记录 / 36 项断言全过**；合并 A/B 证据 `logs/gate4_ab_evidence.json`（含 `before`、`after` 全量记录与落库 trace）。浏览器 E2E 新增 `12d` 步骤在真实页面里点击引用并打开第 3 页，截图 `12d_demo_scope_page3.png`。

### 11.6.6 重跑命令与结果

| 命令 | 结果 |
| --- | --- |
| `python tests/gate4_rag_regression.py --phase before/after` | before 62/46、after 51/36，全部真实 HTTP 断言通过 |
| `python tests/http_e2e_gate2.py` | **113 条记录 / 60 项断言全过**（TXT 段改在 `DS2026_TEST`） |
| `node web/tests/browser_e2e_gate3.mjs` | **104 条记录 / 57 项断言全过，19 张真实截图 SHA-256 全部互不相同** |
| `cd web && npm run build` | exit 0（64 modules） |
| `python -m unittest discover -s tests -p "test_*.py"` | **122 OK**（新增 8 项 `test_gate4_prompt.py`） |
| `python -m pytest -q tests` | **122 passed + 39 subtests** |
| `python tests/gate4_secret_scan.py` | 175 个文本交付文件，密钥/JWT/密码匹配 0，`.env` 不在 diff |

本轮新增/修改文件：`backend/app/rag/prompt.py`、`backend/app/config.py`、`backend/app/cli.py`（`move-document`）、`.env.example`、`.gitignore`（放行自编演示 PDF）、`tests/test_gate4_prompt.py`、`tests/gate4_rag_regression.py`、`tests/gate4_make_demo_pdf.py`、`tests/gate4_cleanup_demo_history.py`、`tests/gate4_secret_scan.py`、`tests/http_e2e_gate2.py`、`tests/test_gate2_second_review.py`（版本断言改为动态一致）、`web/tests/browser_e2e_gate3.mjs`，以及三个交付文档。证据：`logs/gate4_*.log/json`、`logs/gate3_ui_screenshots/`（本轮重拍）、`logs/gate4_diff.patch` / `logs/gate4_diff_stat.txt`（202 个文本交付文件、累计约 4.9 万行，以 `logs/gate4_diff_stat.txt` 为准，运行中的 uvicorn 日志会继续增长；二进制演示 PDF 因 Git 的 astextplain textconv 会中断 diff 输出而单独作为文件交付，其 sha256 前缀 `f0c79784345e` 与页数/文字层由 `logs/gate4_make_pdf.log`、`logs/gate4_import_final.log` 与单测核对）。

HTTP E2E 重跑在展示账号 `gate2_demo` 产生的 7 条测试对话已由 `tests/gate4_cleanup_demo_history.py` 清理（含 1 feedback / 21 message_sources / 9 chat_turns / 18 messages），**展示账号仍为 3 条不重复干净历史**（`logs/gate4_demo_history_cleanup.json`）。

### 11.6.7 边界（不扩大解释）

1. A/B 与全部重跑仍是**链路/契约证据，不是效果评估**：§3 的 36 个完整 T 用例仍全部「未执行」，**未进入 50 题评估**，无 Hit@5 / 回答正确性 / 引用支持度 / 人工确认 / 拒答率等评估数字，未伪造结果。
2. 未改 RAG 检索、chunker、引用映射与 HTTP 语义；拒答仍由提示词 + 既有 `INSUFFICIENT_MARKER` 分支实现，未加关键词黑名单式硬拦截。
3. 演示 PDF 是**明确标注的项目演示资料，不是任课教师真实考试范围**；`DS2026_TEST` 是独立测试课程，不承担演示功能。
4. `docker`/`psql` CLI 仍不可用，nginx 容器代理未实测；未做公网部署。唯一注入仍是一次 UI 503 错误分支。

## 11.7 第 5 关：chunk 一致性修复 + 50 题标注集与第一轮基线（2026-12-24，第 4 关验收 PASS 后）

**范围**：按《GATE4_评审意见.md》先修 `move-document` 的冗余列一致性，再冻结配置、建立 50 题标注集并跑第一轮真实基线。**未改 UI、未新增教师端、未改检索/prompt/chunk/top_k/模型/资料版本**。

### 11.7.1 数据一致性修复

`backend/app/cli.py` 新增 `sync_chunk_course_ids()` / `chunk_course_mismatches()`；`cmd_move_document` 在同一事务更新 `documents.course_id` 后由父链重算 `chunks.course_id`，并断言全库 0 不一致行才提交；新增维护者命令 `sync-chunk-course` 修存量。真实库一次修正 29 行（`data_structures_ch1` 27 + `course_qa_citation_notes` 2），433 个 chunk 全库 0 不一致。检索 SQL 仍是 `WHERE d.course_id = :course_id` 父链过滤，未回退到冗余列。

`tests/gate5_chunk_course_consistency.py` 在真实 PostgreSQL 上做 12 项断言：生产数据 0 不一致、回滚式事务模拟完整 move 序列（父表更新先制造不一致 → 同一 helper 修复 → 全局 0 不一致）、检索 SQL 合同、189 条历史引用可读、真实 embedding + pgvector 探测确认 DS2026 Top5 不含测试课程 chunk。相关回归：unittest 122 OK、pytest 122 passed+39 subtests、gate4 `--phase after` 51/36、HTTP E2E 113/60（`logs/gate5_regressions.log`）。

### 11.7.2 冻结配置

`logs/gate5_frozen_config.json`：`grounded-v3`、`top_k=5`、`text-embedding-v4` 1024 维、`space_id=b8d03f672e93e11108ae67d4d193f64b`、`qwen3.8-flash`、`chunk_size=800`/`overlap=120`、4 个 ready/current 版本与 8 个 RAG 源文件 SHA-256。`tests/gate5_eval_run.py` 每次先核对哈希与语料，漂移即中止。

### 11.7.3 50 题标注集

`eval/gate5_question_set.json`：20 基础概念 / 10 概念比较 / 10 跨章节·跨文档 / 10 无答案（考试范围·老师要求 5 + 相关概念存在但细节缺失 5）。每题标注类型、可回答/无答案、PDF 名 + 物理页码 + 原文短语、参考要点与等价说法、标注日期/人/出处；**先标注后运行，未用系统回答反推标准答案**。`tests/gate5_resolve_gold.py` 在真实库解析出 63 个不重复 gold chunk 并核验页码/文件名，10 道无答案题的特征词在 402 个冻结语料 chunk 中命中数均为 0。

### 11.7.4 第一轮基线真实结果

`tests/gate5_eval_run.py` 对 50 题各开新会话跑真实 `/chat`（真实 embedding → pgvector Top5 → `qwen3.8-flash` → 落库），`tests/gate5_eval_score.py` + `tests/gate5_citation_spotcheck.py` 计算指标。完整数字、耗时、错误类型与案例见 **`eval/GATE5_基线报告.md`**，此处只列摘要：

| 指标 | 真实结果 |
| --- | --- |
| Hit@5（40 道可回答问题） | **35/40 = 87.50%**；页码级 Hit@5（页面区间重叠）同为 35/40 |
| 参考要点关键词覆盖率（`any_of` 子串匹配） | **逐题均值 89.79%**、**微平均 138/153 = 90.20%**（口径不同，分开写）；29/40 题要点全覆盖 |
| 第二模型要点评审（同供应商，非独立第三方） | `qwen3.7-plus` 40 次调用全成功：fully_correct 25 / partially_correct 15 / incorrect 0；只表示参考要点覆盖 |
| 无答案正确拒答（in-sample 基线） | **10/10 = 100%**（`insufficient_evidence` + 固定文案 + `sources=[]`）；不宣称泛化拒答率 |
| 引用原文可定位性 | **140/140** `pdf_text_confirmed`（原 PDF 物理页文本比对）；自动分层：标注原页 50 / 要点关键词重叠 54 / 两者都无 36 |
| 引用语义支持度 | 仅**分层抽查 24 条**：22 supported / 2 partial / 0 unsupported；**其余 116 条未逐条语义核验** |
| 耗时（平均 ms） | embedding 227.55、检索 53.19、生成 12634.86、后端总 12959.93、HTTP 总 12993.57（p95/最大见报告） |
| review flags / 错误标签 | 20 `citation_without_annotated_support`（review flag，不是错误引用率）、11 `incomplete_key_points`、5 `retrieval_miss`、39 `clean`（无真实错误标签）；generation_error / 错误拒答 / 无答案误答均 0 |

错误分析：主要瓶颈是 `top_k=5` 下跨章节/跨文档题所需片段未同时进入 Top5（X01/X05/X07、C01/C06）；要点缺失多为检索覆盖不足而非幻觉（B16、C06 明确表示"片段未直接给出…不能依据片段确定/建议核实"）；X02 是生成侧未取用已在候选内的 chunk 282；B17 为关键词等价说法漏判。36 条 `no_annotated_support` 是"不在标注 gold/关键词内"的 review flag，分层抽查多为教材小结/Q&A/相关章节的补充证据，不是错误引用率。标注由**维护者侧 AI 助手辅助完成，非人类评审**；复核同样由维护者侧 AI 助手完成，不是第三方人类评审。

### 11.7.5 重跑与边界

`tests/test_gate5_contract.py` 新增 13 项契约测试（含标注集结构、gold 解析、冻结配置、基线分母一致性、第二模型与生成模型不同、140 条 PDF 核对、维护者侧复核记录）。最终回归：unittest **135 OK**、pytest **135 passed + 224 subtests**、HTTP E2E **113/60**、浏览器 E2E **104/57 + 19 张截图哈希全不同**、`npm run build` exit 0、`python tests/gate4_secret_scan.py` **215 个文本交付文件 0 匹配，`.env` 不在 diff**。HTTP E2E 在展示账号产生的 12 条测试对话已清理，`gate2_demo` 仍 3 条干净历史（`logs/gate5_cleanup_run.log`）。增量证据：`logs/gate5_diff.patch` / `logs/gate5_diff_stat.txt`（241 个文本交付文件 / +79447 行，含大量真实证据 JSON；运行中的 uvicorn 日志会继续增长）。

边界：**本轮只报告基线，未根据错误分析改动任何配置变量**；无答案 10/10 是 grounded-v3 加固后的 in-sample 基线；140 条引用中 116 条只由原 PDF 文本比对 + 要点关键词覆盖，未做逐条语义判断。仍未做公网部署，nginx 容器代理未实测。

### 11.7.6 2026-12-26 口径修订（按《GATE5_评审意见.md》，只改表述不改数字）

评审独立复算 Hit@5=35/40、chunk 一致性 0 不一致。按评审意见把下列口径改准，未重跑 50 题、未改变任何真实数值：

1. "140 条引用支持度全部确认" → **引用原文可定位性 140/140**；**引用语义支持度仅分层抽查 24 条**（22 supported / 2 partial / 0 unsupported），其余 116 条未逐条语义核验；`citation_without_annotated_support` 归为 review flags，不是错误引用率。拆分后 `clean` 由 26（把 review flag 也算标签）改为 39（无真实错误标签）。
2. "人工要点评分" → **参考要点关键词覆盖率（`any_of` 子串匹配）**；**89.79% 是逐题均值**、**138/153=90.20% 是微平均**，分开写；"WorkBuddy 人工阅读标注" → "**维护者侧 AI 助手辅助标注，非人类评审**"（`eval/gate5_question_set.json` 的 `meta.annotator` / `scoring_note` 同步）。
3. "qwen3.7-plus 独立评审" → **第二模型要点评审（同供应商，非独立第三方）**；fully/partially/incorrect 只表示参考要点覆盖，不代表整体正确性。
4. 无答案 10/10 明确为 **grounded-v3 加固后的 in-sample 基线**，不宣称泛化拒答率。
5. `page_hit_at_5` 由页码相等改为**页面区间重叠**（`page_start <= page <= page_end`）；`tests/gate5_eval_score.py` 复算仍为 35/40，Hit@5 仍 35/40。指标键名同步为 `reference_point_keyword_coverage` / `second_model_point_review` / `citation_locatability` / `citation_semantic_spot_check` / `review_flags` / `error_labels`。详见 `eval/GATE5_基线报告.md` §8、`logs/gate5_score_wording_fix.log`。

---

## 11.8 第 5 关第 2 轮：TOP_K 5→8 单变量实验与回退（2026-12-26）

**范围**：先按《GATE5_评审意见.md》改准报告口径（§11.7.6，未重跑 50 题），再做评审建议的单变量实验：只把运行时 `TOP_K` 从 5 调到 8，其余 `grounded-v3`、`text-embedding-v4` 1024 维、`qwen3.8-flash`、chunk 800/120、4 个 ready/current 资料版本与 8 个源文件 SHA 全部不变；冻结文件 `logs/gate5_frozen_config.json` 未修改。完整对照见 **`eval/GATE5_TOPK对照报告.md`** 与 `logs/gate5_topk_comparison.json`。

### 11.8.1 真实前后对照（同 50 题，各 50 次真实 `/chat`）

| 指标 | TOP_K=5 | TOP_K=8 | Δ |
| --- | --- | --- | --- |
| Hit@5（40 可回答）/ 页码级 Hit@5（页面区间重叠） | 35/40 / 35/40 | 35/40 / 35/40 | 0 |
| Hit@full_k（实际候选 ∩ gold） | 35/40 | 39/40 | +4 |
| 参考要点关键词覆盖率 `any_of`：逐题均值 / 微平均 | 89.79% / 138÷153=90.20% | 92.92% / 143÷153=93.46% | +3.13pp / +3.26pp |
| 要点全覆盖题数 / 第二模型要点评审 fully | 29/40 / 25 | 31/40 / 29 | +2 / +4 |
| 无答案正确拒答（in-sample） | 10/10 | 10/10 | 0 |
| 引用原文可定位性 | 140/140 | 192/192 | 引用总数 +52 |
| 引用语义支持（仅分层抽查 24 条） | 22 supported / 2 partial / 0 unsupported | 23 supported / 1 partial / 0 unsupported | 未语义核验 116→168 条 |
| HTTP 总耗时 平均 / p95（ms） | 12993.57 / 36406.41 | 18229.51 / 45972.35 | +5235.94 / +9565.94 |
| 生成耗时 平均 / p95（ms） | 12634.86 / 36056.95 | 17833.89 / 45573.77 | +5199.03 / +9516.82 |
| 真实 total_tokens 平均（prompt / completion / total） | 3197.20 / 1240.72 / 4437.92 | 4635.46 / 1436.94 / 6072.40 | +44.98% / +15.82% / +36.83% |

逐题变化仅 5/40 题：B16、C01、C06、X07 要点覆盖改善，X04 从 1.0 退到 0.75；`incomplete_key_points` 11→9，`retrieval_miss` 仍 5，`citation_without_annotated_support` 20→24 是 review flag 不是错误引用率。引用语义抽查由维护者侧 AI 助手逐条阅读回答/chunk 原文/原 PDF 页文本完成（`eval/gate5_topk8_manual_review.json`），**非第三方人类评审**；TOP_K=8 轮唯一 `partial` 为 B09[8]（结论句在相邻 chunk 108）。

### 11.8.2 Held-out：10 道未见过的无答案问法

`eval/gate5_heldout_set.json`（2026-12-26 标注，与 50 题不重名）：6 道新考试范围/老师要求类措辞 + 3 道"相关概念存在但细节缺失" + 1 道换课程 `DS2026_TEST`。`tests/gate5_heldout_verify.py` 在真实语料（DS2026 402 chunks + DS2026_TEST 29 chunks）核验全部 `absence_terms` 命中 0、`problems=[]`。真实 `/chat`：TOP_K=8 **10/10 拒答**，回退后的 TOP_K=5 **10/10 拒答**，全部 `insufficient_evidence` + 固定文案 + `sources=[]`，`reason=model_insufficient_evidence_marker`；H10 的候选只来自 `DS2026_TEST` 自己的两个文件，无跨课程泄漏。该组为 10 道无答案负例的小样本观察，不与 baseline 10/10 合并统计，不宣称通用拒答率。

### 11.8.3 决策：回退 TOP_K=5

按"若无明显收益就回退"：**Hit@5 与页码级 Hit@5 完全未变**，正确性代理指标只有边际改善且集中在 5/40 题（含 1 题退步），同一批 50 题反复调参有过拟合风险；成本却是生成平均 +41.15% / p95 +26.39%、HTTP 总平均 +40.30%、真实 total_tokens +36.83%。拒答侧（in-sample 与 held-out）两轮相同，引用抽查均无 unsupported。因此判定无明显收益，`.env` 已改回 `TOP_K=5` 并重启后端，真实探测 `candidates=5`、冻结哈希与语料仍一致（`logs/gate5_final_config_probe.json`）。TOP_K=8 的全部真实记录保留为可比证据，未删除、未回改；本轮没有同时改 prompt、chunk 或模型。

### 11.8.4 重跑、契约与边界

`tests/test_gate5_contract.py` 增至 **23 项**（新增口径键名、页面区间重叠、held-out 标签核验、单变量一致性、对照/token/回退证据断言）。最终回归：unittest **145 OK**、pytest **145 passed + 353 subtests**（见 `logs/gate5_topk_final_tests.log`）、HTTP E2E **113/60**、浏览器 E2E **104/57 + 19 张截图哈希全不同**、`npm run build` exit 0。HTTP E2E 在展示账号产生的 6 条测试对话已清理，`gate2_demo` 仍 3 条干净历史。增量证据 `logs/gate5_topk_diff.patch` / `logs/gate5_topk_diff_stat.txt`、密钥扫描 `logs/gate5_topk_secret_scan.log`。

边界：全部数字来自真实运行与真实落库，未伪造；未把关键词覆盖率当正确率、未把引用原文可定位性当语义支持率 100%、未把 Hit@5 当回答正确率；正确性不是单一模型自评，标注与复核均为维护者侧 AI 助手辅助、非人类评审；未做 UI 改动、未新增教师端、未做公网部署。

---

## 11.9 第 6 关批次 A：引用定位、真实流式回答、历史自动归类（2026-12-26）

**范围**：只做批次 A（A1/A2/A3）。未改检索、`grounded-v3` prompt、chunk 800/120、`TOP_K=5`、`qwen3.8-flash`、50 题题集、冻结配置与评估实验；未重跑 50 题；未删除或伪造引用；未用"拿到完整答案后逐字打字"冒充流式；未在工作区外另起项目；**未进入批次 B**。

### 11.9.1 A1 evidence anchor（真实定位粒度）

`backend/app/rag/anchor.py` 用确定性文本匹配（difflib，不调用 LLM）从**含 [n] 的回答句子**匹配 chunk 中真实原文片段，得到 chunk 内局部字符偏移；`anchor_for_chunk()` 在 `message_sources` 写入的同一事务里，用导入时同一 PDF 解析器重建的**逐字符页码映射**算 `anchor_page`。迁移 `0003_message_sources_anchor.py` 已在真实库执行（`alembic_version=0003_message_sources_anchor`，5 列齐全）。旧消息由 `/sources/{id}` 用保存的答案+片段动态重算并持久化一次，失败则显式 `fallback`：完整片段 + 页码范围提示，不空白、不伪造高亮/页码。

真实案例：消息 572 的 `[4]`（source 739，chunk 256）→ `anchor_page=217`、偏移 538–652，高亮"插入排序（insertion sort）…基准元素…"；`/sources/739` 返回 `pdf_url=/sources/739/file#page=217`；真 Chrome 打开 PDF 显示 **217 / 348**，页面正文即"11.4 插入排序"。同一 chunk 256 讲冒泡的引用（source 752，消息 580）→ 高亮"时间复杂度为𝑂(𝑛²)…冒泡…flag 优化"，不与插入排序段混淆；片段两侧原文均保留。另修一个真实前端 bug：后端偏移是 **Python 码点**索引，JS `String.slice` 是 UTF-16 码元索引，教材 chunk 里的数学斜体 `𝑂`/`𝑛` 是代理对，会使高亮校验失败；`SourcePanel.vue` 改用 `Array.from()` 按码点切分。当前库内 `matched=38`、`fallback=10`、旧行 `NULL=551`（按需动态重算）。

### 11.9.2 A2 真正流式回答

`backend/app/providers/generation.py` 增加 `GenerationStream`（`stream:true`，只转发 `delta.content`，`reasoning_content` 只计数不转发，不做中途重放）；`backend/app/rag/streaming.py` 的 `DeltaSanitizer` 缓冲跨 delta 的 `[` 片段、只放行本轮允许的 [n]、抑制 `INSUFFICIENT_EVIDENCE`；`ask_stream()` 发出 meta/stage/delta/final/error，最终文本、引用校验、`completed` 与 `message_sources` 只在 final 阶段由原 `_finalize()` 写入；原 `POST /chat` 仍走非流式 `ask()`。新增 `POST /chat/stream`（NDJSON，`fetch ReadableStream` + 60ms 节流渲染 + 自动滚动 + TTFT + final 清洗文本重渲染）；断开/失败由同线程 `gen.close()` 写 `failed`+`retryable`，租约心跳与 `client_request_id` 幂等继续有效。

真实 HTTP（`logs/gate6_stream_http_final.json`）：正常问 116 个 delta（全部转发）、`ttft_ms=13359.39`、`total_ms=16723.67`、`lease_renewals=10`、`sources=4`，DB turn 318=`completed`；同 rid 重放得到同一 `message_id=596` 且无 delta；拒答轮 `stream_deltas=3`、`stream_deltas_forwarded=0`、**`stream_marker_suppressed=true`**、`insufficient_evidence`、无来源。中断轮 turn 310 最终为 `failed / GENERATION_FAILED`，不是 stale `pending` 租约（断开后约 0.25s 观察窗口内立即重试会拿到 `turn_in_progress` + `retryable:true`，随后同 rid 可接管；`logs/gate6_stream_stale_retry_evidence.json` 的 turn 307 已验证接管成功）。

真 Chrome（`web/tests/browser_e2e_gate6.mjs`，`logs/gate6_browser_evidence.json`）：`03_stream_mid.png` 是 final 之前抓到的半句"根据本次课程资料整理：插入排序（…生成中·首字 5281 ms"；MutationObserver 记录到 30+ 个不同文本长度且全部发生在 `phase=streaming`；流式期间 `.cite-link` 数恒为 0、无无效大编号、无 marker 闪现；final 后 11 个真实可点击引用；拒答轮标记为"资料不足"且全程无 marker、无伪打字。**TTFT 仍慢（HTTP 13.36s / 浏览器 5.3–10.9s）**，按约束未改模型、未关思考，留作另开实验。

### 11.9.3 A3 历史自动归类

`web/src/utils/topics.ts` 纯前端确定性关键词规则（7 组），无 LLM、无 API、无迁移；`ChatView.vue` 增加"按主题 / 按时间"切换与组内时间倒序，占位标题归"其他"。真 Chrome 验收：插入/冒泡→排序算法，中序/遍历→树与遍历，期末/复习→复习与考试，TXT/PDF→课程资料使用，`新对话`→其他；7 组顺序、计数、组内时间倒序、切换到"今天/更早"再切回均通过。

### 11.9.4 回归、证据与改动清单

| 项 | 结果 |
| --- | --- |
| 单元测试 | `pytest -q` **158 passed + 353 subtests**（新增 `tests/test_gate6_batch_a.py` 13 项，含锚点/DeltaSanitizer/事件序列/UTF-16 偏移契约）；`logs/gate6_final_pytest.log` |
| HTTP E2E（原有） | `tests/http_e2e_gate2.py` **113 记录 / 60 断言 PASS**；`logs/gate6_http_e2e_gate2.log` |
| HTTP E2E（新增流式） | `tests/gate6_stream_http_verify.py` PASS；`logs/gate6_stream_http_final.json` |
| 浏览器 E2E（真 Chrome，复审修正后重跑） | **59 断言 PASS，10 张截图哈希全不同**；`logs/gate6_browser_evidence.json`、`logs/gate6_browser_screenshots/` |
| 前端构建 | `npm run build`（vue-tsc + vite）exit 0 |
| 密钥扫描（复审修正后） | `logs/gate6_secret_scan.log`：**288 个文本交付文件、0 命中**，`env_in_diff=false`；`git diff`/`--cached`/untracked 三处均无 `.env`，`git check-ignore` 命中 `.gitignore:6:.env`。此前 2 处命中是 README §0 明文演示密码，已按复审要求删除，**不作为可接受命中保留** |

真实浏览器证据：`logs/gate6_browser_evidence.json`（含 10 张截图 SHA-256、59 条断言、A1/A2/A3 逐项数据）、`logs/gate6_browser_e2e.log`、`logs/gate6_browser_screenshots/01..09_*.png`（01/02 主题分组、03 流式中间态、04 流式完成、05 拒答中间态、06 同 chunk 冒泡锚点、06b 冒泡片段局部放大、07 拒答完成、08 消息 572 [4] 锚点、09 PDF 217/348）、`logs/gate6_browser_e2e_run.log`。

改动文件清单（代码/迁移）：
`backend/app/rag/anchor.py`（新）、`backend/app/rag/streaming.py`（新）、`backend/alembic/versions/0003_message_sources_anchor.py`（新）、`backend/app/providers/generation.py`、`backend/app/rag/chat.py`、`backend/app/api/routes.py`、`web/src/api/client.ts`、`web/src/api/types.ts`、`web/src/components/SourcePanel.vue`、`web/src/views/ChatView.vue`、`web/src/styles.css`、`web/src/utils/topics.ts`（新）；新增测试与验收脚本 `tests/test_gate6_batch_a.py`、`tests/gate6_stream_http_verify.py`、`web/tests/browser_e2e_gate6.mjs`；文档 `PROGRESS.md` 本节。证据与日志均为新增/追加文件，不改动任何冻结评估资产。

边界与未做：批次 B 未进入；未改提示词以支持新题/课外题；未改 RAG 参数或重跑 50 题；未做公网部署；`stream_marker_suppressed` 仅在拒答轮为 true；TTFT 慢的问题按要求另开实验，不在本批同时改模型/思考开关。密钥扫描必须 0 命中，README §0 早期明文密码已删除并轮换凭据，详见 §11.9.5。

### 11.9.5 批次 A 复审修正（凭据阻断项 + 证据质量，2026-12-26）

**复审结论**：A1 引用锚点、A3 历史归类通过；A2 真流式机制通过但等待体验未解决；README 明文密码为阻断项，修好并重扫为 0 命中前不 commit。

1. **删除交付文本中的可登录凭据**：`README.md` §0 表格里 `gate2_demo` / `gate2_other` / `gate3_ui_qa` 的明文密码全部替换为 `<从本机 .env 读取>`，注明对应键名 `DEMO_STUDENT_PASSWORD` / `GATE3_QA_PASSWORD`；§4.2 环境变量表、§7 第 7 条、§0 说明文字同步改为"凭据只在 `.env`、脚本运行时读取、不写日志/证据"。顺带修正 `v1.0.0` 定位里"无流式输出"的过期表述，指向本节 §11.9。**没有把任何命中写成"已知可接受"。**
2. **轮换已外泄凭据**：README §0 曾在 `11db93d` 提交并由用户明确要求推送到 `origin/main`（`854b2cb`），按复审"重新生成凭据"处理：用真实 Argon2id 路径重置 `gate2_demo`、`gate2_other`（共用 `DEMO_STUDENT_PASSWORD`）与 `gate3_ui_qa` 的密码哈希，更新本机 `.env` 的这两个键（不打印值）。真实 HTTP 验证：三个账号新密码登录 200、旧密码登录 401（`logs/gate6_credential_rotation_evidence.json`，不含密码值）。历史提交 `11db93d`/`854b2cb` 中残留的旧值仍在 Git 历史里但**已失效**；未改写提交历史，若需彻底清除可由维护者决定是否 force-push 重写。
3. **扫描与 diff**：`python tests/gate4_secret_scan.py` → `logs/gate6_secret_scan.log`：**288 个文本交付文件、0 命中**，`env_in_diff=false`；`git diff`/`--cached`/untracked 三处均无 `.env`，`git check-ignore -v .env` → `.gitignore:6:.env`。另对 README、PROGRESS、浏览器/HTTP/轮换证据逐一检查 `.env` 中每个敏感值，均无出现。
4. **截图证据复验发现并修掉一个真实 UI bug**：复审指出 `06_bubble_anchor.png` 显示插入排序段而 JSON 的 hit 是冒泡段。实测不是"滚动未完成"，而是 `SourcePanel.vue` 用 `hit.offsetTop` 计算 `box.scrollTop`，而 `<mark>` 的 `offsetParent` 是 `position:fixed` 的 `.source-panel`，导致**多滚了整个抽屉头部高度**：source 752 修复前 `scrollTop=720`（最大值），`hit_top_in_box=-173`，高亮完全在可见窗口之外。改为用 `getBoundingClientRect()` 相对差值计算后，752 为 `snippet_scroll_top=447.33`、`hit_top_in_box=100`、`hit_bottom_in_box=186`、`hit_visible_in_snippet=true`，UI 确实滚到"时间复杂度…冒泡…flag 优化"段；source 739 为 `632.67`、锚点 100–209px，同样完整可见。
5. **取证时机**：`web/tests/browser_e2e_gate6.mjs` 新增 `settleDrawer()`：等待 `.source-panel` 的 `getAnimations()` 全部 finished + 400ms（覆盖 0.22s slide / 0.18s fade），再轮询 `scrollTop` 连续 3 次不变且 >0 才断言并截图；对 752 额外验证高亮矩形完整落在片段可见窗口内并新增局部截图 `06b_bubble_snippet_crop.png`。`06_bubble_anchor.png` 与 `08_demo_anchor_217.png` 均已重拍，无半透明重影。
6. **重跑结果**：真 Chrome **59 断言 PASS / 10 张截图哈希全不同**（`logs/gate6_browser_evidence.json`）；`pytest -q` **158 passed + 353 subtests**；原 HTTP E2E **113 记录 / 60 断言**；`tests/gate6_stream_http_verify.py` PASS（172 delta 全转发、同 rid 重放 `message_id=640`、拒答 `stream_marker_suppressed=true`）；`npm run build` exit 0；密钥扫描 0 命中。

**TTFT 未在本轮处理**：按复审要求不改模型、不做 `enable_thinking=false` 实验、不展示内部思维链。重采证据里 HTTP `ttft_ms=4753.64` / `total_ms=8904.72`、浏览器首字 7578ms，与上一轮 13359ms / 5281ms 差异说明**波动很大**，不能据此宣称提速；下一轮单独做"先记录 reasoning_tokens/TTFT、再单变量测非思考模式"的对照实验，质量退化明显则回退。当前仍如实标注 TTFT 慢。

**状态**：修完 1–2（阻断项与证据复验）后等待用户确认再 git commit；**未进入批次 B**，未做 TTFT 实验，未改模型/检索/prompt/chunk/TopK/50 题题集/冻结配置。

## 11.10 第 6 关 TTFT 单变量实验（2026-12-26，12 题 A/B，仅复审不做长期改动）

**问题**：`qwen3.8-flash` 的隐藏推理是否是首字慢的主因？只关思考、不动其余任何配置。未进入批次 B；未改 prompt、TopK、chunk、embedding、模型、资料、UI、`.env`。

**能力确认**：官方文档（`help.aliyun.com/zh/model-studio/deep-thinking`、`.../3016808.html`）列 `qwen3.8-flash` 为**混合思考模式、默认开启**，支持 `enable_thinking=false`（等价档位 `reasoning_effort=none`）。真实 API 探测：无额外参数时 delta 含 `reasoning_content`、`usage.completion_tokens_details.reasoning_tokens=31`；传 `enable_thinking=false` 后 HTTP 200、delta 无 `reasoning_content`、无独立推理 token（`logs/gate6_ttft_capability.json`）。**无需换模型、未硬造参数。**

**预注册**：`eval/gate6_ttft_preregistration.json`（运行前固定，含判据与样本）：50 题中固定 10 道可回答题 `B01 B03 B09 B20 C01 C03 C05 X01 X03 X10`（基础概念/概念比较/跨章节跨文档，含跨文档 X10）+ 2 道无答案题 `N01 N02`；每题两臂各自新建会话、按固定顺序 A/B 交错；同一组题、同一问题文本。判据：TTFT 中位数降≥30%、总耗时中位数降≥20%（"明显下降"的预注册量化解释，待复审确认）、质量无明显退化；达标也**只交证据**，不做 50 题确认、不改 `.env`。

**单变量实现**：仅新增 opt-in 实验通道 `X-Gate6-Thinking: off`，且只在后端进程带 `GATE6_TTFT_EXPERIMENT=1` 时生效（进程环境变量，`.env` 中无此项，实验后进程恢复默认）；用 `ContextVar` 把开关传给 provider，**不修改任何冻结 RAG 源文件**（`chat.py` 哈希等于 `09c6402`；其 Gate5 冻结哈希差异来自批次 A 的 `ask_stream`，两臂完全相同）。A 臂无该头部、payload 与生产逐字节相同；B 臂 payload 仅多顶层 `enable_thinking=false`。冻结检查（`logs/gate6_ttft_raw_results.json.freeze`）：prompt/retriever/chunker/citations/config/constants/openai_compatible 七个哈希不变，配置 `grounded-v3`/TopK5/800-120/v4-1024/`qwen3.8-flash`/space_id 不变，corpus 不变。

**真实运行**：`tests/gate6_ttft_run.py` 对运行中 `/chat/stream` 跑 24 次真实请求（12 题 × 两臂），逐题落盘 `logs/gate6_ttft_raw_results.json`；`tests/gate6_ttft_score.py` 用第 5 关同一 `any_of` 关键词覆盖与 `qwen3.7-plus` 第二模型要点评审算质量。**不记录、不展示内部思维链**，只记 `reasoning_tokens` 计数与可见答案。

| 指标（主口径：10 道可回答题） | A thinking-on | B thinking-off | 变化 |
| --- | --- | --- | --- |
| TTFT 中位数 / p95 / 均值 ms | 10991.96 / 21565.77 / 11776.90 | 1016.73 / 1643.70 / 1112.71 | **-90.75%**（p95 -92.4%） |
| TTFT 全分布 ms | 4063, 4376, 8209, 8704, 9002, 12981, 13896, 15194, 19777, 21566 | 860, 862, 871, 877, 984, 1050, 1173, 1189, 1619, 1644 | 两臂几乎不重叠 |
| 总耗时中位数 / p95 ms | 13688.30 / 28044.02 | 4368.83 / 6553.46 | **-68.08%** |
| 总耗时（12 题全量）中位数 ms | 10822.19 | 3991.14 | -63.1% |
| `reasoning_tokens` 中位数 / 字段出现 | 861 / 12 | 无字段 / 0 | 供应商 `usage.completion_tokens_details` 提供该计数 |
| `completion_tokens` / `prompt_tokens` 中位数 | 1085.5 / 3152 | 327 / 3116 | 输出 token 大幅下降，输入近乎相同 |

2 道无答案题按设计**无可见正文 delta（TTFT 为 null）**，两臂均 `insufficient_evidence` + 固定拒答文案 + `sources=[]`，正确拒答 2/2；24 次运行 `http_status=200`、无 error、无 marker 闪现、无失效引用/编造引用、无错误拒答/无答案误答（错误标签 12/12 `clean`）。质量：参考要点关键词覆盖逐题均值 **0.925 → 0.925**、微平均 **0.9211 → 0.9211**（same `any_of` 自动指标，非正确率）；第二模型要点评审 A = 6 fully / 4 partially，B = **7 fully / 3 partially**，无 incorrect（`logs/gate6_ttft_judge_results.json`；同供应商非独立第三方）。C05、X10 在 B 更好，X03 在 B 从 fully 降为 partially，属小样本逐题波动，未见系统性退化。

**判定**：预注册 4 项质量检查全 true、两项降幅远超门槛 → **达标**（`logs/gate6_ttft_comparison.json`、`logs/gate6_ttft_report.md`）。但按指令**仅提交证据复审**：未改 `.env`、未做完整 50 题确认、未进入批次 B、未长期启用该开关。运行态已恢复默认 thinking-on，`logs/gate6_ttft_postrun_guard.json` 验证无进程开关时实验头被忽略（仍返回 `reasoning_tokens=388`）。边界：12 题小样本、n=10 时 p95 等于最大值，应看全分布；第二模型同供应商；关键词覆盖非正确率；不把本次 12 题当整体质量重评；上一轮 13.36s / 4.75s 的波动正是必须看分布的原因。回归：pytest 158 passed + 353 subtests；密钥扫描 302 文件 0 命中、`env_in_diff=false`。

## 11.11 第 6 关 TTFT 完整 50 题确认（2026-12-28，负结果：未达标，保持 thinking-on）

**前置提交**：`bea8997`（docker-compose 仅回环 `127.0.0.1:5432:5432`）；`5ebab94`（README 迁移示例改为期望 `0003_message_sources_anchor`）；`1cd13ca`（确认预注册 + runner；预注册在**开始任何有效 /chat/stream 请求前**按复审要求把关键词覆盖下降门槛从 0.05 收紧到 0.02，`amendment` 字段记录 2026-12-28T09:16:00+08:00 与说明）。8:25 仅有 healthz 的旧 uvicorn/vite 日志保留并另存为 `logs/gate6_ttft_confirm_failed_attempt_0825_*.log`，不计入结果。

**方案与校验**：原 `eval/gate5_question_set.json` 50 题（40 可回答 + 10 无答案）+ `eval/gate5_heldout_set.json` 10 道无答案题；A=thinking-on（不发实验头），B=同模型同配置仅 `enable_thinking=false`；奇数题 A→B、偶数题 B→A；每题每臂独立 `POST /conversations` 新会话（120 个会话 ID 全不同）。后端与 runner 进程均带 `GATE6_TTFT_EXPERIMENT=1`，真实 `/chat/stream`，冻结检查通过（grounded-v3 / TopK5 / chunk 800/120 / text-embedding-v4 1024 / qwen3.8-flash / 语料未变），smoke 生效（A reasoning_tokens=151，B 无该字段）。不记录/不展示思维链，仅记 `reasoning_tokens` 计数。100 主记录 + 20 held-out 全部完成，无传输错误、无 5xx、无 marker 闪现。

**延迟（主口径 40 道可回答题，单位 ms）**：

| 指标 | A thinking-on | B thinking-off | 变化 |
| --- | --- | --- | --- |
| TTFT 中位数 / 均值 / p95 | 20079.34 / 22119.83 / 46424.69 | 10246.33 / 10097.38 / 14711.37 | **-49.0%** |
| 服务端 metrics TTFT 中位数 | 15139.90 | 4986.97 | - |
| 总耗时中位数（40 可回答） | 23121.42 | 13449.93 | **-41.8%** |
| 总耗时中位数（50 全量） | 22172.97 | 13345.05 | **-39.8%** |
| 总耗时 p95（40 可回答） | 52570.28 | 19756.30 | - |

tokens（50 题×2 臂）：A reasoning_tokens 字段 50/50（中位 600.5、均值 900.7），B 0/50；completion_tokens 中位 A=913 / B=316.5。

**质量（原 Gate5 口径）**：Hit@5 与页码级 Hit@5 两臂均 35/40=0.875（与基线一致）；关键词覆盖 macro A=0.8979 / B=0.9146（下降 -0.0167，即 B 略高，满足 ≤0.02）、micro A=0.902 / B=0.915；50 题内 10 道无答案两臂均 10/10 正确拒答；无 incorrect、无错误拒答、无无答案误答（50 题内）、无无效引用（角标无 source=0、后端剔除无效编号=0）、引用原文可定位性两臂全部 `pdf_text_confirmed`（A 148 / B 141 条）。第二模型要点评审（qwen3.7-plus，同供应商非独立第三方）：**A=27 fully / 13 partially，B=23 fully / 17 partially，incorrect 两臂均 0**；逐题变化 8 题（B12/B19/C01/C04/C10/X08 fully→partially，B16/X10 partially→fully）。held-out 10 题单独报告：**A=9/10（H07 输出 completed + 1 条引用，回答文字称资料未给出该数值，按预注册口径计为无答案误答；Gate5 基线 10/10），B=10/10**。

**判定**：预注册门槛中 TTFT 降幅、总耗时降幅、关键词覆盖、无 incorrect、无禁止错误标签、50 题无答案拒答、引用可定位性均通过；但两项未通过——①第二模型 fully_correct 由 27 降至 23（预注册要求不减少）；②held-out 两臂 10/10 未达成（A=9/10）。按 `action_if_fail`：**未达标，保持/回退 thinking-on，如实保留负结果，不启用该开关**。

**回退与守门**：确认结束后已终止实验后端，重启为不带 `GATE6_TTFT_EXPERIMENT` 的普通后端（PID 30252），`tests/gate6_ttft_confirm_postrun_guard.py` 发送 `X-Gate6-Thinking: off` 探针，返回 `reasoning_tokens=195` → 实验头被忽略、thinking 仍开启（`logs/gate6_ttft_confirm_postrun_guard.json`）。未改 `.env`、未把实验头转正式配置、未进入批次 B。

**证据**：`eval/gate6_ttft_confirm_preregistration.json`、`tests/gate6_ttft_confirm_run.py`、`tests/gate6_ttft_confirm_score.py`、`tests/gate6_ttft_confirm_postrun_guard.py`、`logs/gate6_ttft_confirm_raw_results.json`、`logs/gate6_ttft_confirm_judge_results.json`、`logs/gate6_ttft_confirm_pdf_check.json`、`logs/gate6_ttft_confirm_comparison.json`、`logs/gate6_ttft_confirm_report.md`、`logs/gate6_ttft_confirm_review_worksheet.txt`、运行日志与 `logs/gate6_ttft_confirm_secret_scan.log`（322 个文本文件 0 命中、`env_in_diff=false`，`.env` 未进入 diff/暂存/未跟踪清单）。

## 11.12 独立缺陷项：held-out H07 无答案拒答契约（2026-12-28）

**背景**：第 6 关 TTFT 完整确认 A 臂（thinking-on）在 held-out H07（“教材有没有给出快速排序在 100 万条数据上的实测内存峰值（MB）？”）返回 `completed` + 1 条 source，正文称“本次提供的片段没有给出……实测内存峰值（MB）……[4]”。违反契约：无答案必须 `insufficient_evidence` + 固定拒答文案 + `sources=[]`。

**根因**：①`grounded-v3` 规则 5 只在“B 类考试范围无依据”或“片段完全无法提供定义/规则/步骤”时要求输出 `INSUFFICIENT_EVIDENCE`；H07 属“相关概念存在但具体细节缺失”，模型按规则输出带引用的“资料未给出”说明；②后端只把 `INSUFFICIENT_EVIDENCE` 标记或零有效引用转成拒答，带有效 `[4]` 的“资料未给出”说明因此被当作 `completed` 并落库 source。**未修改冻结 prompt / 检索 / 模型 / `.env`**。

**修复**：新增纯函数模块 `backend/app/rag/refusal.py::is_absence_only_answer`（窄口径：资料主语 + 否定给出类动词 + 对象与问题关键词 ≥2 个 bigram 重叠，或仅含“仅/只提到”让步句；有“但给出了……”正向转折或“辅助理解示例”时不触发），在 `chat.py` 生成后、引用解析前拦截，统一走固定拒答分支（`reason=absence_claim_without_answer`，`valid=()` → `sources=[]`）；流式与 `/chat` 非流式均生效。保留正常有引用答案与带正向转折答案不被误转。

**回归测试**：新增 `tests/test_gate6_h07_refusal_contract.py`（12 项：H07 原答案与列举相关片段变体、正向转折、辅助示例、实质内容、无关问题、单泛词重叠、流式/非流式最终事件与无 `INSERT INTO message_sources`、正常答案保持 completed 等）。全量 `pytest -q`：**170 passed + 353 subtests**（另把 `tests/test_gate1_followup.py` 对 `.env` 被跳过描述行的断言从 `==1` 放宽为 `<=1`，适配此前已注释掉该行的 `.env`，未改 `.env`）。

**真实验证**：重启普通后端（无 `GATE6_TTFT_EXPERIMENT`）后对 H07 发一次真实 `/chat/stream`（不计入 50 题批次）：`http 200`、`status=insufficient_evidence`、`answer=当前课程资料不足以回答这个问题`、`sources=[]`、`reason=model_insufficient_evidence_marker`（本次模型直接输出拒答标记；带引用“资料未给出”变体由确定性守门与单测覆盖），证据 `logs/gate6_h07_refusal_fix_verify.json`。未重跑 50 题、未启用实验开关、未改 `.env`、未进入批次 B。

**报告修正**：`logs/gate6_ttft_confirm_report.md` 重复的两个 `## 6` 已改为 `## 6. 失败/回退说明` 与 `## 7. 边界与说明`，并同步修正 `tests/gate6_ttft_confirm_score.py` 生成器（`--reuse-judge` 重新生成，判定与数值不变）。密钥扫描 327 个文本文件 0 命中、`env_in_diff=false`。

## 11.13 H07 守门复审返工（2026-12-28，复审不通过后的重做，待复审；不改变 Gate6 TTFT 负结果）

**复审结论（不通过）**：`ca4ef21` 的 `is_absence_only_answer` 范围过宽——`refusal.py` 在关键词 bigram 重叠 ≥2 时直接 `return True`，未要求整条回答 absence-only；真实历史答案回放会误伤 Gate6 确认 A/B16、B/C05、A/C06、A/X07、B/X07 五条 completed 可回答题（B/C05 第二模型判 fully_correct），以及 Gate5 基线 B16/C05、TopK=8 B16/C05/C06。现有 12 项测试和真实 H07 探针（走的是 `model_insufficient_evidence_marker`）均未覆盖该分支。**11.12 的“修复”不得视为已验收**；结论保持：Gate6 TTFT thinking-off 仍不启用、保持 thinking-on、不改 `.env`、不进入批次 B。

**先撤下再重做**：提交 `eb7bc59` 从 `chat.py` 撤下守门调用并恢复普通后端（无实验开关），随后重做判定并重新接入。新判定为**整条回答级**：按句切分后，每一句都必须是①引导/标题（无事实主张）②对问题的缺料声明（`_ABSENCE_RE` 命中且对象与问题 bigram 重叠 ≥2）③让步句（句首为资料主语 + 仅/只/主要 + 列举动词）；且至少存在一句缺料声明；任一句为实质内容（定义/步骤/对比/结论）即不转换。正向转折改为否定感知（“但未列出/但没有给出”不算正向转折，“但给出了算法步骤”仍算）；`辅助理解示例` 仍一票否决。

**永久负例**：`tests/fixtures/refusal_negative_real_answers.json` 固化 11 条真实历史 completed 答案（Gate6 确认 A/B16、B/C05、A/C06、A/X07、B/X07；Gate5 基线 B16/C05/C06；Gate5 TopK=8 B16/C05/C06），测试断言全部不得转换，并新增“B/C05 真实答案经 ask_stream 仍 completed + 有 sources”的流程测试、以及“实质内容 + 高重叠缺料句”构造负例。正例除 H07 原答案与列举相关片段变体外，加入本次真实探针产生的变体（PROBE-01/PROBE-02）。

**历史回放**：新增 `tests/gate6_h07_refusal_replay.py`（只读，不调模型/不写库），对 Gate6 确认 81 + Gate5 基线 40 + Gate5 TopK8 40 + Gate6 pilot 20 = **181 条 completed** 记录回放：**命中 1 条（仅 Gate6 确认 A/H07，预期），可回答题误伤 0**，`clean=true`，证据 `logs/gate6_h07_refusal_replay.json`。全量 `pytest -q`：**174 passed + 364 subtests**。

**守门真实路径**：重启普通后端（无 `GATE6_TTFT_EXPERIMENT`）后，用新设计、批次外的无答案问题发真实 `/chat/stream`（每题新会话）：第一次探针 `logs/gate6_h07_guard_live_probe_attempt1.json` 中 PROBE-01（即 H07 同题）模型输出「提供的教材片段中没有给出…[1..5]…现有片段主要涉及…但未列出…」未被拦截，暴露“但未列出”被正向转折误判的漏判，遂修正否定感知并加入正例；重启后复探 `logs/gate6_h07_guard_live_probe.json`：PROBE-01 由模型生成带引用缺料答案（`marker_in_deltas=false`，非 marker 路径），经守门转为 `status=insufficient_evidence`、`reason=absence_claim_without_answer`、固定拒答文案、`sources=[]`、`http 200`，证明守门分支在真实请求中生效。未改 prompt/检索/TopK/chunk/embedding/模型/资料/.env，未重跑 50 题批次。密钥扫描 335 个文本文件 0 命中、`env_in_diff=false`；证据与测试不含思维链。

## 11.14 H07 守门第二轮复审返工（2026-12-28，待复审；不改 Gate6 TTFT 负结果）

**第二轮复审（不通过）**：`49b7d00` 的旧版 11 条误伤和 181 条回放已确认修好，但仍有三类可复现误伤：①同一句内缺料声明后接实质结论（“没有给出…，但快速排序的平均时间复杂度为 O(n log n)，且不稳定”）；②短列表项含结论（“- 快速排序不稳定”）被 `_is_heading` 放行；③Markdown 加粗行含结论（“**快速排序不稳定**”）被放行。**11.13 的返工不得视为已验收**；结论不变：Gate6 TTFT thinking-off 不启用、保持 thinking-on、不改 `.env`、不进入批次 B。

**先撤下再重做**：提交 `78777c0` 从 `chat.py` 撤下守门调用并重启普通后端；重做后重新接入 `49b7d00` 之后的下一提交。新判定为**整条回答 + 子句级**：
- 标题/引导行必须无任何否定或断言词（`未/没/无/非/不/是/为/指/即/采用/稳定/不同/…`），否则算 substantive；带结论的加粗行、短列表项不再放行。
- 缺料句按 `，,；;` 拆子句：除缺料子句外，每个子句只能是引导片段、另一缺料子句、让步/列举子句或无语结论的中性续写；同句“但…为/是/不稳定”等结论子句直接判 substantive。
- 让步句必须是资料主语 + 仅/只/主要 + 列举动词，或中性“片段提到/说明/主要集中…”且整句无结论标记（`是/为/不同/稳定(?!性)/O(…)` 等），转折后的子句必须是缺料子句。

**永久负例**：`tests/fixtures/refusal_negative_real_answers.json` 扩至 **17 条**：原 11 条真实历史答案 + 本轮 3 条复审反例（同句对比结论、列表项结论、加粗标题结论）+ 3 条真实探针中带实质结论的 completed 答案（PROBE-02/03/04）。新增单测覆盖 3 条反例 `is_absence_only_answer == False` 与对应 `ask_stream` 行为（带引用变体保持 `completed`、`reason=answered_with_valid_citations`、写入 `message_sources`；无引用 CE3 走 `no_valid_citation_after_cleanup` 而非 absence guard）。正例新增第二轮真实探针变体（ROUND2_PROBE01/05）。

**回放与测试**：181 条 completed 历史回放仍**命中 1 条（仅 A/H07，预期），可回答题误伤 0**，`clean=true`（`logs/gate6_h07_refusal_replay.json`）。全量 `pytest -q`：**179 passed + 373 subtests**；H07 专项 21 passed + 20 subtests。密钥扫描 339 个文本文件 0 命中、`env_in_diff=false`。

**真实守门探针**：普通后端（无 `GATE6_TTFT_EXPERIMENT`）真实 `/chat/stream`、批次外无答案题、每题新会话。`logs/gate6_h07_guard_live_probe_round2_attempt1.json` 显示在加入中性列举支持前，PROBE-01（H07 同题）模型输出“没有给出…具体数据 + 编号列出相关片段与‘空间效率’定义”被保守判 completed；补充中性“片段对…的说明主要集中…”让步支持后复探 `logs/gate6_h07_guard_live_probe.json`：PROBE-01 模型再次输出带引用缺料答案（`marker_in_deltas=false`、5 条引用），守门转为 `status=insufficient_evidence`、`reason=absence_claim_without_answer`、固定拒答文案、`sources=[]`、`http 200`；证明新守门在真实请求中生效。未改 prompt/检索/TopK/chunk/embedding/模型/资料/.env，未重跑 50 题批次。

## 11.15 H07 守门第二轮复审后续返工（2026-12-29，待复审；不改 Gate6 TTFT 负结果）

**复审意见（不通过）**：`d140ef9` 仍存在可复现误伤——①同句缺料后接“但……为/是/采用”等实质内容被判 absence；②`_is_heading` 放行短列表项/加粗结论行（“- 快速排序不稳定”、“**快速排序不稳定**”）。要求先撤下 `chat.py` 守门调用，修好并补永久负例、`ask_stream` 行为测试、181 条回放、全量测试与真实守门探针后再交复审。**11.14 的返工不得视为已验收**；Gate6 TTFT 仍保持 thinking-on、不启用 thinking-off、不改 `.env`、不进批次 B。

**先撤下**：提交 `d299aab` 从 `chat.py` 移除守门调用并重启普通后端（无 `GATE6_TTFT_EXPERIMENT`，`/healthz` 200），待判定修好后再接回。

**判定加固**（`backend/app/rag/refusal.py`）：
- 缺料句切分除 `，,；;` 外，追加按对比连词 `但是/但/不过/然而/可是/却/而是` 切分；对比连词后的片段必须自身是缺料声明且不含断言词，因此无逗号的“没有给出X但……为 O(n log n)”“……但快速排序采用分治策略”不再被当作 absence。
- 缺料句内非缺料子句（让步/列举/续写）使用更严格的 `_CLAIM_RE`（含 `是/为/采用/使用/基于/依赖/包含/包括/不稳定/稳定(?!性)/O(…)` 等）判定，捕获“且/同时……采用……”“……是稳定的”等续写中的实质主张。
- `_is_heading` 补充 `O(` 结论标记；加粗/短列表/Markdown 标题中的“不稳定”“采用分治策略”等均判 substantive。
- 识别“因此，依据本次提供的教材片段，不能确认教材给出了该实测内存峰值”类总结句（依据/提供的教材片段框定 + `不能确认` 缺料动词），修复真实探针暴露的漏判；_CONCESSION_RE 与标题结论判定未放宽，避免误伤真实答案。

**永久负例与行为测试**：`tests/fixtures/refusal_negative_real_answers.json` 扩至 **23 条**：原 17 条（真实历史答案 + CE1–CE3 + 真实探针答案）+ 本轮 CE4–CE9（无逗号对比+为、对比+采用、同时+采用、且+是、加粗标题+采用、Markdown 标题+不稳定）。`tests/test_gate6_h07_refusal_contract.py` 新增对应单测、真实探针 ROUND3_PROBE01 正例与“因此…不能确认”正例，以及 CE4–CE9 带引用变体经 `ask_stream` 保持 `completed`/`answered_with_valid_citations`/写入 `message_sources` 的行为测试；H07 专项 **25 passed + 41 subtests**，全量 `pytest -q` **183 passed + 394 subtests**。

**回放与真实探针**：`logs/gate6_h07_refusal_replay.json` 重跑 181 条 completed 历史记录：**命中 1 条（仅 Gate6 确认 A/H07，预期），可回答题误伤 0，`clean=true`**。普通后端（无 `GATE6_TTFT_EXPERIMENT`）真实 `/chat/stream` 批次外探针：前 6 次尝试模型多输出含实质内容的 partial answer 或 `INSUFFICIENT_EVIDENCE`，均未被误拦（`logs/gate6_h07_guard_live_probe_round3_attempt1..6.json`）；第 7 次 `logs/gate6_h07_guard_live_probe.json` 中 PROBE-05 模型输出带引用的缺料答案，守门转为 `status=insufficient_evidence`、`reason=absence_claim_without_answer`、固定拒答文案、`sources=[]`、`marker_in_deltas=false`，`guard_path_proven=true`，PROBE-01–04 保持 `completed`。未改 prompt/检索/TopK/chunk/embedding/模型/资料/.env，未重跑 50 题批次，证据不含思维链。

## 11.16 H07 守门第三轮复审返工（2026-12-29，待复审；不改 Gate6 TTFT 负结果）

**复审意见（不通过）**：`a8dd79c` 仍把五类实质回答判成 absence-only：`### 快速排序比冒泡排序快`、`### 快速排序需要额外空间`、`### 快速排序通过分治实现排序` 三个带结论 Markdown 标题；`根据本次课程资料整理，快速排序的平均时间复杂度为 O(n log n)：` 这一带结论的引导行；以及无标点续写 `本次资料没有给出快速排序的实测内存峰值同时其平均时间复杂度为 O(n log n)。`。复审要求停止扩充结论词黑名单，改为**保守白名单**（不确定为纯缺料/让步时一律保持 completed），并在复审通过前**不要**把守门调用接回 `chat.py`。**11.15 的返工不得视为已验收**；Gate6 TTFT 仍保持 thinking-on、不启用 thinking-off、不改 `.env`、不进入批次 B。

**先撤下**：提交 `adbc425` 从 `chat.py` 移除守门调用与 import，重启不带 `GATE6_TTFT_EXPERIMENT` 的普通后端（`/healthz` 返回 `{"status":"ok","gate":2}`）；最终 HEAD **保持撤下状态**。

**保守白名单重写**（`backend/app/rag/refusal.py`，提交 `5596f45`）：
- 默认保持 `completed`：任一语句不能被正向识别为纯结构标题、纯引导行、严格缺料句或纯中性让步句，即为 `substantive` 使整条回答保留。
- 标题只接受闭集 `_STRUCTURAL_HEADINGS` 中的纯结构标签（共同点/复杂度/稳定性/总结等），Markdown 标题、加粗行、列表项或普通行带任何其他文字（包括“比…快”“需要额外空间”“通过…实现”）均不算标题。
- 引导行必须为资料引导 + 枚举中性尾词（整理/内容/信息/说明/总结/分析/对比/区别等 + 如下）+ 冒号；带复杂度结论的引导行直接 substantive。
- 缺料句使用整子句模板（材料主语 + 缺料动词 + 对象），对象只能由问题目标引文或封闭目标词表组成（数字须出现在问题中），任何尾随续写/结论 token 都拒绝；对比连词后的片段必须自身是严格缺料声明。
- 让步句要求首个子句含材料主语 + 提及/列举动词，整句每个子句都必须能被**封闭中性词表**（主题名词、提及动词、结构助词、枚举的评估方法短语）完整切分；词表不含 是/为/采用/使用/基于/稳定/快/慢/需要/实现/比较级/公式等谓语或结论 token；`但/不过/然而` 后必须是严格缺料声明。`辅助理解示例` 仍一票否决。

**永久负例与测试**：`tests/fixtures/refusal_negative_real_answers.json` 扩至 **28 条**，新增 CE10–CE14 对应上述 5 例（带引用版本）。`tests/test_gate6_h07_refusal_contract.py` 新增：5 条原句纯函数负例；5 条带引用变体经 `ask_stream` 保持 `completed`/`answered_with_valid_citations`/写入 `message_sources`；5 条无引用变体走 `no_valid_citation_after_cleanup` 而非守门。由于守门调用按复审要求处于撤下状态，两条正向拒答流程测试以 `skipUnless(chat 含守门调用)` 标注待接回后自动生效。H07 专项 **26 passed, 2 skipped, 61 subtests passed**；全量 `pytest -q` **184 passed, 2 skipped, 414 subtests passed**。

**回放**：`tests/gate6_h07_refusal_replay.py` 重跑 181 条 completed 历史记录：**命中 1 条（仅 Gate6 确认 A/H07，预期），可回答题误伤 0，`clean=true`**。

**真实守门探针**（仅探针期间在工作区临时接入守门，不提交；探针后立即还原并重启撤下状态后端）：普通后端（无 `GATE6_TTFT_EXPERIMENT`）真实 `/chat/stream`、批次外无答案题、每题新会话。第 1 次 `logs/gate6_h07_guard_live_probe_round4_attempt1.json` 模型在 4 题中输出了含算法原理/复杂度结论的 partial answer（非纯缺料），保守守门正确保持 `completed`，无命中；第 2 次 `logs/gate6_h07_guard_live_probe.json` 中 PROBE-01 模型输出纯缺料答案（“本次提供的片段没有给出……数值。片段只涉及……时间复杂度/缓存/优化/哨兵划分/评估方法/比较”），守门转为 `status=insufficient_evidence`、`reason=absence_claim_without_answer`、固定拒答文案、`sources=[]`、`marker_in_deltas=false`、`guard_path_proven=true`，`thinking_chain_in_evidence=false`。探针后 `git checkout -- backend/app/rag/chat.py` 还原撤下状态并重启普通后端（`/healthz` 200、Vite 200）；未改 prompt/检索/TopK/chunk/embedding/模型/资料/.env，未重跑 50 题批次。

## 11.17 H07 闭环：守门按第四轮复审通过结论接回（2026-12-29）

**复审结论**：第四轮 `4fb6c18` 白名单实现通过，可原样接回；但“实现通过”不等于“已接回验收”，运行态需在接回并重跑证据后闭环。

**最小接回**（`dbcf9c3`）：仅改 `backend/app/rag/chat.py`（+17 行）：恢复 `from app.rag.refusal import ABSENCE_ONLY_REASON, is_absence_only_answer`，在 `INSUFFICIENT_MARKER` 分支之后、`resolve_citations` 之前接入守门调用，命中时写 `status=insufficient_evidence`、`answer=FIXED_INSUFFICIENT`、`reason=absence_claim_without_answer`、`sources=[]`。未改判定逻辑（`refusal.py`）、prompt、检索、模型、TopK、chunk、embedding、资料或 `.env`。

**测试与回放（接回后重跑）**：
- H07 专项：`28 passed, 61 subtests passed`，原两个 `skipUnless(守门已接入)` 的正向流程测试实际执行并通过，**无 skip**。
- 全量 `pytest -q`：**186 passed, 414 subtests passed**（原 184 passed + 2 skipped），无 skip。
- 181 条历史 completed 回放：`total_hits=1`（仅 Gate6 确认 A/H07）、`false_positives=0`、`clean=true`；各来源 81/40/40/20 条全部零误伤。

**真实守门探针**（普通后端、无 `GATE6_TTFT_EXPERIMENT`、真实 `/chat/stream`、批次外无答案题、每题新会话）：
- 第 1 次（`logs/gate6_h07_guard_live_probe_reattached_attempt1.json`）：未命中；PROBE-02 走 `model_insufficient_evidence_marker`，其余带实质内容或新措辞（如“本次给定片段”“这一具体数值”，不在保守白名单内）保持 `completed`。按保守原则不做放宽。
- 第 2 次（`logs/gate6_h07_guard_live_probe.json`）：PROBE-05 命中守门，`status=insufficient_evidence`、`reason=absence_claim_without_answer`、`answer=当前课程资料不足以回答这个问题`、`sources=[]`、`marker_in_deltas=false`、`guard_path_proven=true`、`thinking_chain_in_evidence=false`；其余 4 题保持 `completed`。
- 接回后后端日志 `logs/gate6_h07_guard_reattached_uvicorn.log`；服务为普通后端（未带 `GATE6_TTFT_EXPERIMENT`），`/healthz` 200 `{"status":"ok","gate":2}`，Vite 200，PostgreSQL 5432 正常。

**状态**：H07 运行态缺陷闭环（守门已接回并验证），证据见上；Gate6 TTFT 负结果不变：保持 thinking-on、不启用 thinking-off、不改 `.env`、不进入批次 B、未重跑 50 题。

## 12. 学生端移除账号密码登录界面（2026-12-29）

**需求**：学生端不要账号密码登录界面；打开即直接进入（演示账号自动建立会话），顶栏移除“登出”按钮。不改变后端对未认证请求的 401 合同、不把演示密码下发到浏览器、不改 `.env`、不改 Gate6 任何结论与参数。

**后端**（`backend/app/api/routes.py`）：
- 新增 `POST /auth/demo-login`（无请求体）：服务端读取本机 `.env` 的 `DEMO_STUDENT_USERNAME`（默认 `gate2_demo`）与 `DEMO_STUDENT_PASSWORD`，校验 Argon2id 哈希后签发与 `/auth/login` 完全相同的 JWT + HttpOnly Cookie；凭据不出服务端、不写日志。未配置或校验失败返回 `503 DEMO_LOGIN_UNAVAILABLE` 且不种 Cookie。
- 保留 `POST /auth/login` 供脚本与历史 E2E 使用；`current_student` 鉴权、401 行为、`student_id` 只取自 token 的契约不变。抽公共 `_verify_student_password` / `_session_response`。

**前端**（`web/src`）：
- 删除 `LoginView.vue` 与 `/login` 表单路由（`/login` 重定向 `/courses`）。
- `api.client.ts` 新增 `demoLogin()`（`/auth/demo-login`），401 处理器排除该路径避免递归；`session.load()` 在 `/auth/me` 401 时自动调用 `demoLogin()` 再读 `/auth/me`。
- 路由守卫只等待 `session.load()`，不再跳登录；全局 401 处理器清会话后静默重建演示会话（不跳登录页）；`App.vue` 移除登出按钮与登出逻辑，未建立会话时显示提示条而非登录表单。

**验证**：
- `web` TypeScript 类型检查通过；`vite build` 通过（`LoginView` 不再进入构建产物）。
- 无头 Chrome 实测 `http://127.0.0.1:5173/`：自动落到 `/courses`，页面无 `input[type=password]`、无 `.login-card`，顶栏显示 `gate2_demo`，课程列表正常渲染（截图 `logs/demo_autologin_ui.png`）。
- 接口：未登录 `GET /courses` 仍 401；`POST /auth/demo-login` 200 并种 HttpOnly `session` Cookie；随后 `/auth/me` 200、`/courses` 200。普通后端（无 `GATE6_TTFT_EXPERIMENT`）运行于 8000，PID 见 `logs/demo_autologin_uvicorn.log`，`/healthz` 200。
- 新增单测 `test_demo_login_unavailable_without_configured_password`（未配置密码时 503 且无 Set-Cookie）；全量 `pytest -q` **187 passed, 414 subtests passed**。
- 文档同步更新 `README.md`、`ARCHITECTURE.md` §6.1/路由说明、`web/.env.example`。Gate6 TTFT 仍保持 thinking-on、不启用 thinking-off、不改 `.env`、不进入批次 B；H07 守门保持已接回闭环状态。

## 13. 项目开源（2026-12-30）

- 新增 `LICENSE`（MIT，Copyright © 2026 dingqiheng-6356），提交 `f7e6bf7` 并推送至 GitHub `main`。
- `README.md` 增加 MIT 徽章与「§9 开源说明」（凭据边界、自动演示登录的公开部署提示、演示资料与日志说明、第三方依赖/模型服务声明、Issue/PR 约定）；架构图 `LoginView` 更新为 `CoursesView / ChatView`。
- 开源前扫描：`.env` 未被跟踪；以本机 `.env` 的 8 个密钥/口令值扫描当前工作区与 `git rev-list --objects --all` 全历史 637 个对象，命中 0；推送前 diff 密钥模式扫描 0 命中。
- GitHub 仓库 `dingqiheng-6356/AI-Knowledge-Base-Q-A-Platform` 已设为 **Public**（API 复核 `private=false`、`visibility=public`、自动识别 License=MIT），补充仓库简介与 topics（`rag`、`pgvector`、`fastapi`、`vue3`、`llm`、`knowledge-base`、`postgresql`）；匿名访问仓库页与 `raw.githubusercontent.com/.../main/LICENSE` 均 200。
- 说明：成熟度/已知限制（含历史提交中已失效的旧演示密码、Compose 全栈未实测）继续保留在 README §7；未改动 Gate6 负结果、H07 守门与演示自动登录代码。
