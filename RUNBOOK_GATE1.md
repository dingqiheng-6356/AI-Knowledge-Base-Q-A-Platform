# 第 1 关运行手册（离线资料导入主链路）

适用范围：只做离线导入，`不做`学生端页面、`/chat` 生成、混合检索、评估提升。
本手册是「照着敲就能核对结果」的操作步骤，不是命令清单；每一步都写明了前置条件、预期输出与失败时的处理。

## 0 前置条件（缺一不可，缺了就如实停在这里）

| 条件 | 怎么确认 | 缺失时 |
| --- | --- | --- |
| Docker Desktop / WSL 可用，Compose v2 | `docker compose version` | 不要往下走；记录环境阻塞 |
| Python 3.13 + 后端依赖 | `python -m pip install -r backend/requirements.txt`；国内网络可加 `--index-url https://mirrors.cloud.tencent.com/pypi/simple` | 换可访问镜像或代理；不要跳过依赖 |
| 真实 Embedding 凭据（Provider / 模型名 / 版本 / 实测维度 / 费用预算已确定） | `.env` 中 `EMBEDDING_API_KEY` 非空；`python -m app.cli probe` 成功 | **不得**用假向量、随机数或 hash 冒充，不得把 `.env.example` 的示例维度当实测值 |
| 获准使用的《数据结构》PDF/TXT | 文件在你本机，且有使用授权 | 不得用自造 fixture 冒充课程资料、不得宣称完成真实导入 |
| 密钥不入库 | `.env` 被 `.gitignore` 忽略；日志/diff 中不得出现 key | 立即停止提交并清理 |

配置样例在 `.env.example`；`EMBEDDING_MODEL`、`EMBEDDING_MODEL_VERSION`、`EMBEDDING_DIM` 都是**示例占位值**，必须由真实 Provider 的信息替换，并由 `probe` 实测维度核对。每个 `KEY=VALUE` 必须独占一行（`EMBEDDING_PROVIDER=openai_compatible` 不能粘在注释行后），无 `=` 的说明文字会被加载器跳过并在 `probe` 的 `dotenv.skipped_lines` 中计数。

`app/dotenv.py` 会在 `cli.main()` 和 Alembic `env.py` 启动时自动向上查找最近的 `.env` 并加载，**本机运行不需要任何命令行临时覆盖变量**；已有 shell 环境变量优先（`override=False`），加载结果只输出键名不输出值。

## 1 准备配置

```bash
cd "D:/AI Knowledge Base Q&A Platform"   # 或你的 checkout 路径
cp .env.example .env
# 编辑 .env：填 POSTGRES_PASSWORD、EMBEDDING_API_KEY 与真实模型配置；.env 不提交
```

`DATABASE_URL` 在 Compose 内由 `POSTGRES_*` 自动覆盖为 `@db:5432`；本机非 Compose 运行时才需要指向真实 `localhost:5432` 的 pgvector 实例。

## 2 启动顺序（P1-4 修复点）

一次性 `migrate` job 是 `api` 和 `worker` 的 `service_completed_successfully` 依赖，因此**不需要**手工先跑迁移再启动 worker：

```bash
docker compose up -d --build
docker compose ps
docker compose logs migrate      # 预期：{"ok": true, "command": "alembic upgrade head", ...}
```

预期 `migrate` 状态为 `Exited (0)`，`db` 为 healthy，`api`/`worker` 为 running。
`worker` 启动时会执行真实模型 `probe` 并核对 `ready/current` 版本指纹；没有真实 key 时会以结构化 `ProviderError` 退出——这是**正确的硬失败**，不要用占位 key 绕过。
如果只想单独验证迁移，也可以用等价的手工顺序（必须先完成迁移再起 worker）：

```bash
docker compose up -d db
docker compose run --rm migrate          # 或: docker compose run --rm api python -m app.cli upgrade
docker compose up -d api worker web
```

`python -m app.cli upgrade` 里的 `alembic.ini` 路径按 `cli.py` 所在目录解析（本地 `backend/alembic.ini`，容器 `/app/alembic.ini`），`script_location` 用 `%(here)s/alembic`，与当前工作目录无关。

迁移历史：`0001_initial.py` 建 10 张表（真实库已执行，不再修改）；`0002_import_idempotency_key.py` 删除 4 列的 `uq_dv_import_idempotency` 并重建为六列 `(document_id, content_sha256, chunker_version, chunk_size, chunk_overlap, embedding_space_id)`，与 `importer.py` 的查询一致。本机非 Compose 环境可直接：

```bash
PYTHONPATH=backend python -m app.cli upgrade
PYTHONPATH=backend python tests/verify_0002_real_db.py   # 真实库正反验证，探针行整体回滚
```

预期 `alembic_version=0002_import_idempotency_key`，验证脚本输出 `RESULT: PASS`（CASE A 不同切分配置允许新版本、CASE B/C 六列重复被拒、版本数与 chunk 数不变）。

## 3 核对迁移与探针

```bash
docker compose exec db psql -U "${POSTGRES_USER:-rag}" -d "${POSTGRES_DB:-course_rag}" -c "\dt"
docker compose exec db psql -U "${POSTGRES_USER:-rag}" -d "${POSTGRES_DB:-course_rag}" -c "SELECT extname FROM pg_extension WHERE extname='vector';"
docker compose run --rm api python -m app.cli probe
```

`probe` 预期：`ok=true`、`measured_dim` 为真实模型实测维度、`space_id` 为 32 位指纹，`details.model_identity_verified=true` 且 `details.full_fingerprint_verified=true`。
若服务商不返回 `model` 字段，会得到 `MODEL_IDENTITY_UNVERIFIED`（明确说明"模型身份未独立验证"，拒绝启动）；只有在 `.env` 显式设置 `EMBEDDING_ALLOW_UNVERIFIED_IDENTITY=true` 时才以 `OK_IDENTITY_UNVERIFIED` 降级通过，且报告中 `full_fingerprint_verified=false`——**不能**把它写成完整指纹校验通过。

## 4 真实导入

把获准资料放到维护者目录（如 `data/ingest/data_structures.pdf`），然后在 `api` 容器内以维护者 CLI 操作；学生端没有上传入口。

```bash
docker compose run --rm api python -m app.cli create-course --code DS2026 --name 数据结构 --open
docker compose run --rm api python -m app.cli import --course DS2026 --file /data/ingest/data_structures.pdf
docker compose run --rm api python -m app.cli status --course DS2026
docker compose run --rm api python -m app.cli worker            # 单次领取；也可 keep worker --loop 常驻
docker compose run --rm api python -m app.cli status --course DS2026
```

预期：`import` 返回 `created=true` 与 `space_id`；第一次 `status` 是 `pending`，worker 后变成 `ready` 且 `is_current=true`，`chunks == vectorized > 0`，`error_code` 为空。重复 `import` 同一文件应返回 `created=false`（幂等）；若只改 `CHUNK_SIZE`/`CHUNK_OVERLAP`，应产生**新版本**而不是命中旧版本。

失败排查：`status` 的 `error_code/error_message` 由异常类型分类给出（`PARSE_ERROR`、`EMBEDDING_MODEL_MISMATCH`、`DIM_MISMATCH`、`VERSION_CONFIG_MISMATCH`、`DB_ERROR`、`INTERNAL_ERROR`、`STORAGE_MISSING` 等），不再一律报 `STORAGE_MISSING`。`failed` 版本用 `python -m app.cli retry --version <id>` 显式重试（重置 `attempt_count`、清空该版本 chunks）；`attempt_count` 达到 `MAX_ATTEMPTS` 的过期任务会保持 `failed`，不会无限重领。

## 5 采集一条真实导入的 RAG 证据

```bash
docker compose run --rm api python -m app.cli evidence --version <version_id>
```

预期 `ok=true`，字段包含：`chunk.page_start/page_end`（PDF 为真实 1-based 页码，TXT 为 null）、`chunk_index`、`content_sha256`、`content_preview`、`measured_dim`（`vector_dims(embedding)` 实测）、`embedding_space_id`；`chunking.chunker_version/chunk_size/chunk_overlap`；`version.version_no/status/is_current/embedding_dim/embedding_space_id/provider/model/model_version`；`processing_report`（每批真实模型调用的实测维度、观测模型身份、耗时、指纹）。输出不含 API Key。
`NO_READY_VERSION` / `NO_VECTORIZED_CHUNK` 说明真实导入尚未完成，不是"通过"。

## 6 回归测试（本机，无需 DB/模型）

```bash
cd "D:/AI Knowledge Base Q&A Platform"
python -m compileall -q backend tests
python -m unittest discover -s tests -p "test_*.py" -v
python -m pytest -q tests
PYTHONPATH=backend python -m alembic -c backend/alembic.ini upgrade head --sql > logs/gate1_migration_offline.sql
```

当前真实 `.env` 下编译出 302 行 DDL、`VECTOR(1024)`，并含 0002 的 `DROP CONSTRAINT uq_dv_import_idempotency` 与六列 `ADD CONSTRAINT`。`--sql` 是 Alembic 真实编译出的迁移 SQL（可核对 10 张表、部分唯一索引、触发器、向量维度），**不等于**在真实 PostgreSQL 上执行成功；真实执行仍需 `migrate` job 或上面的本机 `python -m app.cli upgrade`。测试与离线 SQL 都不产生假向量、不冒充 RAG 证据。

## 7 关卡边界

- `api` 当前是标准库 `/healthz` 占位服务，`web` 是静态占位页。第 2/3 关接入正式 API 时必须替换为 FastAPI，不允许保留两套 API 技术栈。
- 检索/生成/引用/反馈/评估集不在本关范围；第 2 关之前不启动。
- 只有完成第 3～5 步并拿到真实证据，第 1 关才具备通过条件；环境不满足时如实报告阻塞，不要为了让关卡"通过"伪造数据库或向量。
