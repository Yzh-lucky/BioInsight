# BioInsight MVP Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans or superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 构建一个基于 DeepSeek API、PubMed 和 NCBI 的生物医学文献/数据检索 Agent，支持有界任务规划、工具调用、多轮追问、证据引用和可审计日志。

**Architecture:** 外层使用有界状态机控制任务生命周期；LLM 负责意图理解、计划生成和答案组织；工具执行器负责参数校验、超时、重试和统一错误；SQLite 保存会话、任务状态、工具调用和 artifact。PubMed 文献检索与 NCBI 序列获取是两个独立数据源，不假设 PMID 到序列的依赖关系。

**Tech Stack:** Python 3.14.8（首选）、FastAPI、Pydantic、httpx、SQLAlchemy、SQLite、Streamlit、pytest、DeepSeek OpenAI-compatible API、PubMed E-utilities、NCBI E-utilities。

**Plan Date:** 2026-11-30

---

## 1. 执行前提

以下条件由用户或运行环境提供，不属于代码任务本身：

- `.env` 中已配置 `LLM_API_KEY`、`LLM_BASE_URL`、`LLM_MODEL`；
- `.env` 中已配置 `NCBI_EMAIL`，建议配置 `NCBI_API_KEY`；
- 运行环境可以访问 PyPI、DeepSeek API、PubMed 和 NCBI；
- API Key 不进入 Git，不粘贴到聊天中；
- 当前 `.venv` 使用 Python 3.14.8。

## 2. Python 版本策略

**首选：当前已安装的 Python 3.14.8。**

只有在满足以下任一条件时，才切换到 Python 3.12：

1. `python -m pip install -e ".[dev]"` 因某个依赖没有 Python 3.14 wheel 而失败；
2. 依赖在 Python 3.14 下安装成功，但导入时出现依赖自身的兼容性错误；
3. 测试或运行中出现可复现的 Python 3.14 专属崩溃，且定位到第三方依赖而非项目代码；
4. Streamlit、Pydantic、FastAPI、SQLAlchemy 或 OpenTelemetry 相关依赖明确声明不支持 Python 3.14。

以下情况不触发版本切换：

- 网络不可用；
- API Key 缺失；
- DeepSeek 或 NCBI 服务端报错；
- 项目代码自身的逻辑错误；
- 测试断言写错。

切换 Python 3.12 时必须执行：

```powershell
py -3.12 -m venv .venv-312
.\.venv-312\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m pytest
```

切换后需要更新 `README.md`、计划文档和后续 CI 的 `python-version`，并记录切换原因到 `docs/environment.md`。

## 3. 总体依赖图

```mermaid
flowchart TD
    T00[T00 环境基线] --> T01[T01 配置/日志/错误]
    T01 --> T02[T02 领域模型与工具契约]
    T02 --> T03[T03 持久化与 Artifact]
    T01 --> T04[T04 LLM 网关]
    T02 --> T04
    T03 --> T04
    T01 --> T05[T05 PubMed 检索]
    T02 --> T05
    T05 --> T06[T06 PubMed 详情]
    T01 --> T07[T07 NCBI 基因解析]
    T02 --> T07
    T07 --> T08[T08 NCBI 序列获取]
    T03 --> T09[T09 工具注册与执行器]
    T05 --> T09
    T06 --> T09
    T07 --> T09
    T08 --> T09
    T04 --> T10[T10 意图解析与规划]
    T09 --> T10
    T09 --> T11[T11 单轮 Agent 状态机]
    T10 --> T11
    T03 --> T11
    T11 --> T12[T12 多轮上下文与追问]
    T03 --> T12
    T04 --> T13[T13 证据回答生成]
    T11 --> T13
    T12 --> T13
    T11 --> T14[T14 FastAPI]
    T12 --> T14
    T13 --> T14
    T14 --> T15[T15 Streamlit 界面]
    T04 --> T16[T16 可观测性与评测]
    T09 --> T16
    T14 --> T16
    T15 --> T17[T17 MVP 验收与发布]
    T16 --> T17
    T17 --> T18[T18 Web 前端迁移]
```

## 4. 任务总览

| ID | 任务 | 前置依赖 | 预期产出 |
|---|---|---|---|
| T00 | 环境基线与依赖验证 | 无 | 可运行的 `.venv`、环境报告 |
| T01 | 配置、日志和错误基础 | T00 | 配置加载、结构化日志、统一异常 |
| T02 | 领域模型与工具契约 | T01 | Session/Task/Plan/Tool 数据模型 |
| T03 | 持久化与 Artifact | T02 | SQLite 仓储、任务记录、文件 artifact |
| T04 | LLM API 网关 | T01/T02/T03 | DeepSeek 客户端、JSON 校验、token 统计 |
| T05 | PubMed 检索工具 | T01/T02 | PMID 检索工具与 fixture |
| T06 | PubMed 详情工具 | T05 | 标题/摘要/期刊/DOI 获取 |
| T07 | NCBI 基因解析工具 | T01/T02 | 基因 ID、规范符号、物种、候选 |
| T08 | NCBI 序列获取工具 | T07 | RefSeq accession、FASTA artifact |
| T09 | 工具注册与执行器 | T03/T05-T08 | Schema 校验、重试、trace |
| T10 | 意图解析与任务规划 | T04/T09 | 结构化计划与澄清决策 |
| T11 | 单轮 Agent 状态机 | T03/T09/T10 | 可完成单轮复杂任务的运行时 |
| T12 | 多轮上下文与追问 | T03/T11 | 指代消解、任务状态复用 |
| T13 | 证据回答生成 | T04/T11/T12 | 带 PMID/accession 的回答 |
| T14 | FastAPI 应用 | T11/T12/T13 | HTTP API 与 OpenAPI |
| T15 | Streamlit 演示界面 | T14 | 可交互的聊天与证据面板 |
| T16 | 可观测性与评测 | T04/T09/T14 | trace、失败注入、评测报告 |
| T17 | MVP 验收与发布 | T15/T16 | 通过验收的可演示版本 |
| T18 | Web 前端迁移 | T17 | React/Next.js 前端方案与实现 |

---

## 5. 详细任务

### T00：环境基线与依赖验证

**目标：** 在 Python 3.14.8 下建立可复现的开发环境，并记录是否需要切换到 Python 3.12。

**前置依赖：** 无。

**涉及文件：**

- Modify: `pyproject.toml`
- Create: `tests/unit/test_environment.py`
- Create: `docs/environment.md`

**主要工作：**

- [x] 在 `tests/unit/test_environment.py` 中写一个失败测试，断言项目依赖可以导入：`fastapi`、`pydantic`、`httpx`、`openai`、`tenacity`、`sqlalchemy`、`streamlit`。
- [x] 运行 `python -m pytest tests/unit/test_environment.py -v`；准备阶段已预装依赖，因此“依赖缺失导致失败”的步骤无法复现并跳过，详见 `docs/environment.md`。
- [x] 激活现有 `.venv`，执行 `python -m pip install -e ".[dev]"`。
- [x] 运行 `python -m pytest tests/unit/test_environment.py -v`，确认通过。
- [x] 运行 `python -m pip check`，确认没有依赖冲突。
- [x] 将 Python 版本、依赖安装结果和兼容性结论写入 `docs/environment.md`。
- [x] 如果触发 3.12 切换条件，记录失败命令、失败包名、错误摘要和切换后的验证结果。

**验证命令：**

```powershell
.\.venv\Scripts\Activate.ps1
python --version
python -m pip install -e ".[dev]"
python -m pip check
python -m pytest tests/unit/test_environment.py -v
```

**预期产出：**

- 可运行的 `.venv`；
- `tests/unit/test_environment.py` 通过；
- `docs/environment.md` 明确记录 Python 版本选择；
- 没有依赖冲突。

**完成标准：**

- 所有核心依赖可以导入；
- `pip check` 返回成功；
- 版本切换条件被明确记录，而不是临时决定。

---

### T01：配置、日志和错误基础

**目标：** 建立统一的配置读取、结构化日志和错误分类，供后续所有模块复用。

**前置依赖：** T00。

**涉及文件：**

- Create: `src/bioinsight/config.py`
- Create: `src/bioinsight/core/__init__.py`
- Create: `src/bioinsight/core/errors.py`
- Create: `src/bioinsight/observability/logging.py`
- Create: `tests/unit/test_config.py`
- Create: `tests/unit/test_errors.py`
- Create: `tests/unit/test_logging.py`
- Modify: `.env.example`

**主要工作：**

- [x] 先写 `tests/unit/test_config.py`，覆盖必填配置缺失、默认值、`.env` 读取。
- [x] 先写 `tests/unit/test_errors.py`，覆盖 `TIMEOUT`、`RATE_LIMITED`、`NOT_FOUND`、`INVALID_MODEL_OUTPUT` 等错误码和 `retryable` 属性。
- [x] 运行测试确认失败。
- [x] 使用 `pydantic-settings` 实现 `Settings`，包含 LLM、NCBI、数据库、artifact 和 Agent 限制配置。
- [x] 在 `errors.py` 定义 `BioInsightError`、`ToolError` 和错误码枚举。
- [x] 在 `observability/logging.py` 实现带 `trace_id`、`session_id` 和 `task_id` 的结构化日志配置。
- [x] 运行测试确认通过。

**验证命令：**

```powershell
python -m pytest tests/unit/test_config.py tests/unit/test_errors.py tests/unit/test_logging.py -v
```

**预期产出：**

- 所有业务模块都可以通过 `Settings` 获取配置；
- 日志可以关联 trace/session/task；
- 异常有统一错误码，不依赖自然语言判断。

---

### T02：领域模型与工具契约

**目标：** 定义整个项目共享的数据模型、任务状态和工具返回协议，避免后续模块自行定义不一致结构。

**前置依赖：** T01。

**涉及文件：**

- Create: `src/bioinsight/domain/__init__.py`
- Create: `src/bioinsight/domain/models.py`
- Create: `src/bioinsight/domain/enums.py`
- Create: `src/bioinsight/tools/base.py`
- Create: `tests/unit/test_domain_models.py`
- Modify: `docs/02-tool-contracts.md`

**主要工作：**

- [x] 先写模型测试，覆盖 `TaskState`、`PlanStep`、`ToolResult`、`ToolError`、`LiteratureArticle`、`GeneRecord`、`SequenceArtifact` 的必填字段和默认值。
- [x] 运行测试确认失败。
- [x] 使用 Pydantic 定义上述模型和枚举。
- [x] 在 `tools/base.py` 定义 `BaseTool` 协议、`ToolContext` 和 `ToolResult` 泛型包装。
- [x] 明确 `SequenceArtifact` 不包含完整序列正文，只包含 accession、长度、路径、来源和 checksum。
- [x] 运行测试确认通过。

**验证命令：**

```powershell
python -m pytest tests/unit/test_domain_models.py -v
```

**预期产出：**

- 统一的领域模型；
- 工具输入输出契约；
- 后续工具和 Agent 不再重复定义数据结构。

---

### T03：持久化与 Artifact

**目标：** 保存会话、任务、工具调用、token 使用和文件 artifact，为多轮对话和调试追踪提供基础。

**前置依赖：** T02。

**涉及文件：**

- Create: `src/bioinsight/storage/db.py`
- Create: `src/bioinsight/storage/models.py`
- Create: `src/bioinsight/storage/repositories.py`
- Create: `src/bioinsight/storage/artifacts.py`
- Create: `tests/unit/test_repositories.py`
- Create: `tests/unit/test_artifacts.py`

**主要工作：**

- [x] 先写仓储测试，覆盖 session、message、task、tool_call、llm_usage 的创建与读取。
- [x] 先写 artifact 测试，覆盖写入 FASTA、读取元数据、checksum 校验和路径越界保护。
- [x] 运行测试确认失败。
- [x] 使用 SQLAlchemy 定义数据库模型和初始化函数。
- [x] 使用 SQLite 实现开发数据库连接。
- [x] 实现 `SessionRepository`、`TaskRepository`、`ToolCallRepository`、`UsageRepository`。
- [x] 实现 `ArtifactStore.save_bytes()` 和 `ArtifactStore.read_metadata()`，所有路径必须解析到 `ARTIFACT_DIR` 内。
- [x] 运行测试确认通过。

**验证命令：**

```powershell
python -m pytest tests/unit/test_repositories.py tests/unit/test_artifacts.py -v
```

**预期产出：**

- SQLite 数据库可以初始化；
- 会话、任务、工具调用和 token 记录可持久化；
- 长序列保存为文件，不进入 LLM 上下文。

---

### T04：LLM API 网关

**目标：** 封装 DeepSeek OpenAI-compatible API，提供超时、重试、结构化输出校验和 token 统计。

**前置依赖：** T01、T02、T03。

**涉及文件：**

- Create: `src/bioinsight/llm/gateway.py`
- Create: `src/bioinsight/llm/schemas.py`
- Create: `tests/unit/test_llm_gateway.py`
- Modify: `docs/01-architecture.md`

**主要工作：**

- [x] 先写 mock 测试，覆盖成功响应、超时、429、非法 JSON、token 使用记录。
- [x] 运行测试确认失败。
- [x] 使用 `openai.AsyncOpenAI` 或兼容客户端实现 `LLMGateway`。
- [x] 从 `Settings` 读取 `LLM_BASE_URL`、`LLM_MODEL` 和 `LLM_API_KEY`。
- [x] 实现 `generate_json()` 和 `generate_text()`。
- [x] 只对网络超时、429、5xx 和非法模型输出做有限重试。
- [x] 将模型名、prompt/completion tokens、延迟和请求 ID 写入 usage 仓储。
- [x] 不记录模型私有思维链，只记录决策摘要。
- [x] 运行测试确认通过。

**验证命令：**

```powershell
python -m pytest tests/unit/test_llm_gateway.py -v
```

**预期产出：**

- DeepSeek 客户端可被其他模块调用；
- 结构化输出失败可被识别；
- token 使用可统计；
- API Key 不出现在日志中。

---

### T05：PubMed 检索工具

**目标：** 使用 PubMed E-utilities 将自然语言查询转换为真实 PMID 列表。

**前置依赖：** T01、T02。

**涉及文件：**

- Create: `src/bioinsight/tools/pubmed.py`
- Create: `tests/unit/tools/test_pubmed_search.py`
- Create: `tests/fixtures/pubmed_esearch.json`
- Modify: `docs/02-tool-contracts.md`

**主要工作：**

- [x] 先写基于本地 fixture 的测试，覆盖日期范围、最大结果数、空结果和 NCBI 429。
- [x] 运行测试确认失败。
- [x] 实现 `PubMedSearchTool.search_literature()`，调用 `esearch.fcgi` 并解析 JSON。
- [x] 请求中携带 `tool`、`email` 和可选 `api_key`。
- [x] 捕获 HTTP 状态码并转换为统一 `ToolError`。
- [x] 返回 `SearchResult`，只包含真实 PMID 和 count。
- [x] 运行测试确认通过。

**验证命令：**

```powershell
python -m pytest tests/unit/tools/test_pubmed_search.py -v
```

**预期产出：**

- `search_literature` 工具；
- 真实 PMID 列表；
- 空结果和限流错误可被上层识别。

---

### T06：PubMed 详情工具

**目标：** 根据 PMID 获取标题、期刊、发表日期、DOI 和摘要。

**前置依赖：** T05。

**涉及文件：**

- Modify: `src/bioinsight/tools/pubmed.py`
- Create: `tests/unit/tools/test_pubmed_details.py`
- Create: `tests/fixtures/pubmed_esummary.json`
- Create: `tests/fixtures/pubmed_efetch.xml`

**主要工作：**

- [x] 先写测试，覆盖单篇、多篇、摘要缺失和无效 PMID。
- [x] 运行测试确认失败。
- [x] 实现 `PubMedDetailsTool.get_article_details()`。
- [x] 使用 `esummary.fcgi` 获取元数据，使用 `efetch.fcgi` 或等价接口获取摘要。
- [x] 将缺失摘要显式标记为 `abstract_available=false`。
- [x] 只保留真实检索结果中的 PMID，不允许模型生成 PMID。
- [x] 运行测试确认通过。

**验证命令：**

```powershell
python -m pytest tests/unit/tools/test_pubmed_details.py -v
```

**预期产出：**

- 完整的 `LiteratureArticle` 列表；
- 摘要缺失状态可见；
- PMID、标题和摘要之间有稳定映射。

---

### T07：NCBI 基因解析工具

**目标：** 将基因符号和物种转换为 NCBI Gene ID、官方符号和别名，处理不存在和歧义情况。

**前置依赖：** T01、T02。

**涉及文件：**

- Create: `src/bioinsight/tools/ncbi_gene.py`
- Create: `tests/unit/tools/test_ncbi_gene.py`
- Create: `tests/fixtures/ncbi_gene_search.json`
- Create: `tests/fixtures/ncbi_gene_summary.json`

**主要工作：**

- [x] 先写测试，覆盖 `TP53 + human`、`Trp53 + mouse`、`TP5X`、多候选和空结果。
- [x] 运行测试确认失败。
- [x] 实现 `NCBIGeneTool.resolve_gene()`，调用 Gene 数据库的 `esearch` 和 `esummary`。
- [x] 明确物种映射策略，第一版至少支持 human 和 mouse。
- [x] 对无结果返回 `NOT_FOUND`，对多候选返回 `AMBIGUOUS_ENTITY` 和候选列表。
- [x] 返回官方符号、Gene ID、物种、别名和来源 URL。
- [x] 运行测试确认通过。

**验证命令：**

```powershell
python -m pytest tests/unit/tools/test_ncbi_gene.py -v
```

**预期产出：**

- `resolve_gene` 工具；
- 基因名错误不会直接进入文献检索；
- 物种歧义可被上层澄清。

---

### T08：NCBI 序列获取工具

**目标：** 根据 Gene ID 获取 RefSeq 转录本序列，并保存为 artifact。

**前置依赖：** T07。

**涉及文件：**

- Create: `src/bioinsight/tools/ncbi_sequence.py`
- Create: `tests/unit/tools/test_ncbi_sequence.py`
- Create: `tests/fixtures/ncbi_nuccore_links.json`
- Create: `tests/fixtures/ncbi_sequence.fasta`
- Modify: `src/bioinsight/tools/ncbi_gene.py`

**主要工作：**

- [x] 先写测试，覆盖有效 Gene ID、多转录本、序列下载成功和下载失败。
- [x] 运行测试确认失败。
- [x] 先完成一次真实 NCBI 序列接口 spike，确认从 Gene ID 到 RefSeq transcript 的可用链路。
- [x] 记录选中的 RefSeq accession、选择规则和无法判定 canonical transcript 时的返回策略。
- [x] 实现 `NCBISequenceTool.get_sequence()`。
- [x] 将 FASTA 写入 `ArtifactStore`，返回 accession、长度、来源 URL、checksum。
- [x] 默认不把完整序列放入 LLM 上下文。
- [x] 运行测试确认通过。

**验证命令：**

```powershell
python -m pytest tests/unit/tools/test_ncbi_sequence.py -v
```

**预期产出：**

- 可下载的 FASTA artifact；
- 明确的 transcript 选择规则；
- 序列来源、长度和 checksum 可追溯。

---

### T09：工具注册与执行器

**目标：** 统一工具注册、参数校验、超时、重试、错误转换和 trace 记录。

**前置依赖：** T03、T05、T06、T07、T08。

**涉及文件：**

- Create: `src/bioinsight/tools/registry.py`
- Create: `src/bioinsight/tools/executor.py`
- Create: `tests/unit/test_tool_executor.py`
- Modify: `src/bioinsight/tools/base.py`

**主要工作：**

- [x] 先写测试，覆盖合法参数、非法参数、超时、429、不可重试错误和成功重试。
- [x] 运行测试确认失败。
- [x] 实现工具注册表，将工具名映射到输入 Schema 和执行函数。
- [x] 实现参数校验，禁止未知字段。
- [x] 实现指数退避，最大重试次数来自 `TOOL_MAX_RETRIES`。
- [x] 每次调用记录工具名、输入摘要、输出摘要、延迟、错误码和重试次数。
- [x] 将所有异常转换为 `ToolResult`，不让未处理异常穿透到 Agent。
- [x] 运行测试确认通过。

**验证命令：**

```powershell
python -m pytest tests/unit/test_tool_executor.py -v
```

**预期产出：**

- 统一的工具调用入口；
- 工具失败不会导致进程崩溃；
- 每次调用可追溯到 trace。

---

### T10：意图解析与任务规划

**目标：** 将用户自然语言转换为意图、实体、假设和结构化执行计划。

**前置依赖：** T04、T09。

**涉及文件：**

- Create: `src/bioinsight/agent/prompts.py`
- Create: `src/bioinsight/agent/intent.py`
- Create: `src/bioinsight/agent/planner.py`
- Create: `tests/unit/test_intent.py`
- Create: `tests/unit/test_planner.py`

**主要工作：**

- [x] 先写 mock LLM 测试，覆盖文献检索、序列获取、组合任务、物种缺失和模糊指代。
- [x] 运行测试确认失败。
- [x] 实现 `IntentParser`，输出 `user_intent`、`entities`、`assumptions` 和 `clarification_needed`。
- [x] 实现 `Planner`，只允许使用工具注册表中的真实工具。
- [x] 计划步骤必须包含 `step_id`、`tool_name`、`args`、`depends_on`、`purpose`。
- [x] 文献检索和序列获取默认并行或顺序执行，不擅自建立 PMID 到序列的依赖。
- [x] 对缺失但可默认的字段记录 assumption，对会显著改变结果的歧义返回澄清请求。
- [x] 运行测试确认通过。

**验证命令：**

```powershell
python -m pytest tests/unit/test_intent.py tests/unit/test_planner.py -v
```

**预期产出：**

- 结构化意图；
- 可验证的任务计划；
- 工具只来自注册表，不出现虚构工具。

---

### T11：单轮 Agent 状态机

**目标：** 把意图解析、规划、工具执行、结果校验和任务状态串联成有界单轮流程。

**前置依赖：** T03、T09、T10。

**涉及文件：**

- Create: `src/bioinsight/agent/state.py`
- Create: `src/bioinsight/agent/runtime.py`
- Create: `tests/unit/test_agent_runtime.py`
- Create: `tests/integration/test_single_turn.py`

**主要工作：**

- [x] 先写 fake LLM + fake tool 测试，覆盖成功计划、工具失败后重试、达到最大步数和计划无效。
- [x] 运行测试确认失败。
- [x] 实现 `AgentRuntime.run_turn()`。
- [x] 每个步骤执行前校验依赖是否已完成。
- [x] 将任务、步骤和工具调用写入仓储。
- [x] 达到 `AGENT_MAX_STEPS` 后停止并返回明确状态。
- [x] 返回 `TaskRunResult`，包含状态、证据、artifact 和错误信息。
- [x] 运行测试确认通过。

**验证命令：**

```powershell
python -m pytest tests/unit/test_agent_runtime.py tests/integration/test_single_turn.py -v
```

**预期产出：**

- 可执行的单轮 Agent；
- 任务状态可持久化；
- 无无限循环风险。

---

### T12：多轮上下文与追问

**目标：** 复用上一轮任务状态和证据，支持“刚才那篇”“第一篇”“换成小鼠”等追问。

**前置依赖：** T03、T11。

**涉及文件：**

- Create: `src/bioinsight/agent/context.py`
- Create: `tests/unit/test_context_resolution.py`
- Create: `tests/integration/test_multi_turn.py`

**主要工作：**

- [x] 先写测试，覆盖选中的 PMID、多个 PMID 的序数引用、上一轮序列和物种切换。
- [x] 运行测试确认失败。
- [x] 实现 `ContextResolver`，从 `TaskState` 和仓储读取活动实体。
- [x] “刚才那篇”优先使用 `selected_pmid`；多个候选时返回澄清。
- [x] 追问翻译时复用已保存的摘要 artifact，不重新检索。
- [x] 物种切换时保留原基因符号，并重新执行基因解析。
- [x] 运行测试确认通过。

**验证命令：**

```powershell
python -m pytest tests/unit/test_context_resolution.py tests/integration/test_multi_turn.py -v
```

**预期产出：**

- 多轮指代可解析；
- 追问不会重复调用无关工具；
- 歧义时会要求澄清。

---

### T13：证据回答生成

**目标：** 基于工具结果生成带 PMID、accession、来源和检索时间的回答。

**前置依赖：** T04、T11、T12。

**涉及文件：**

- Create: `src/bioinsight/agent/answers.py`
- Create: `tests/unit/test_answer_composer.py`
- Create: `tests/integration/test_citations.py`

**主要工作：**

- [x] 先写测试，覆盖文献总结、摘要翻译、序列说明和证据缺失。
- [x] 运行测试确认失败。
- [x] 实现 `AnswerComposer`，只接收已存储的 evidence 和 artifact 元数据。
- [x] 引用 PMID、DOI、accession 和 retrieval time，不允许模型生成不存在的 ID。
- [x] 摘要翻译使用已保存的摘要文本，不重新检索。
- [x] 缺失摘要、序列下载失败或工具重试失败时在回答中明确说明。
- [x] 运行测试确认通过。

**验证命令：**

```powershell
python -m pytest tests/unit/test_answer_composer.py tests/integration/test_citations.py -v
```

**预期产出：**

- 有来源的回答；
- 引用与工具结果一致；
- 失败场景不会被包装成成功。

---

### T14：FastAPI 应用

**目标：** 将 Agent 作为 HTTP 服务暴露，为 Streamlit 和后续 Web 前端提供稳定 API。

**前置依赖：** T11、T12、T13。

**涉及文件：**

- Create: `src/bioinsight/api/app.py`
- Create: `src/bioinsight/api/schemas.py`
- Create: `src/bioinsight/api/routes.py`
- Create: `src/bioinsight/main.py`
- Create: `tests/integration/test_api.py`

**主要工作：**

- [x] 先写 API 测试，覆盖健康检查、创建会话、发送消息、读取任务和下载 artifact。
- [x] 运行测试确认失败。
- [x] 实现 `GET /health`。
- [x] 实现 `POST /sessions`。
- [x] 实现 `POST /sessions/{session_id}/messages`。
- [x] 实现 `GET /tasks/{task_id}`。
- [x] 实现 `GET /tasks/{task_id}/trace`。
- [x] 实现 `GET /artifacts/{artifact_id}`。
- [x] 对工具异常和 Agent 异常返回统一错误结构。
- [x] 运行测试确认通过。

**验证命令：**

```powershell
python -m pytest tests/integration/test_api.py -v
uvicorn bioinsight.main:app --reload
```

**预期产出：**

- 可启动的 FastAPI 服务；
- 自动生成的 OpenAPI 文档；
- Streamlit 可直接调用 API。

---

### T15：Streamlit 演示界面

**目标：** 提供可交互的聊天界面，展示文献、序列元数据、引用和调试 trace。

**前置依赖：** T14。

**涉及文件：**

- Create: `src/bioinsight/ui/streamlit_app.py`
- Create: `.streamlit/config.toml`
- Create: `docs/demo.md`

**主要工作：**

- [x] 先写一个 UI 冒烟检查清单，覆盖启动、发消息、显示引用、下载序列和查看 trace。
- [x] 启动 FastAPI 服务。
- [x] 实现 Streamlit 会话状态和消息输入。
- [x] 展示文献卡片、PMID、摘要状态和 DOI。
- [x] 展示序列 accession、长度、来源和下载按钮。
- [x] 展示 trace 面板，但默认折叠。
- [x] 不在前端保存或展示 API Key。
- [x] 按冒烟清单手工验证。

**验证命令：**

```powershell
streamlit run src/bioinsight/ui/streamlit_app.py
```

**预期产出：**

- 可演示的 Streamlit 页面；
- 文献和序列结果可查看；
- 错误和 trace 对用户可见但不泄漏密钥。

---

### T16：可观测性与评测

**目标：** 对完整流程进行失败注入和自动化评测，验证错误恢复、引用真实性和多轮能力。

**前置依赖：** T04、T09、T14。

**涉及文件：**

- Create: `tests/integration/test_failures.py`
- Create: `scripts/evaluate.py`
- Create: `docs/evaluation-report.md`
- Modify: `tests/integration/test_multi_turn.py`

**主要工作：**

- [x] 先写失败注入测试，覆盖 PubMed 超时、NCBI 429、DeepSeek 非法 JSON、空检索结果和最大步数。
- [x] 运行失败注入测试；现有实现已覆盖这些路径，因此未出现预期中的失败。
- [x] 实现可控的 fake transport 或 monkeypatch，确保测试不依赖真实网络。
- [x] 实现 `scripts/evaluate.py`，读取验收案例并输出成功率、平均延迟和 token 使用。
- [x] 验证所有 PMID 和 accession 都来自工具结果。
- [x] 生成 `docs/evaluation-report.md`。
- [x] 运行全部测试确认通过。

**验证命令：**

```powershell
python -m pytest -v
python scripts/evaluate.py --output docs/evaluation-report.md
```

**预期产出：**

- 失败注入测试通过；
- 可重复的评测脚本；
- 评测报告包含成功率、延迟和 token 指标。

---

### T17：MVP 验收与发布

**目标：** 完成需求文档中的验收案例 A-E，整理运行文档和演示材料，形成可交付 MVP。

**前置依赖：** T15、T16。

**涉及文件：**

- Modify: `README.md`
- Create: `docs/release-checklist.md`
- Create: `docs/demo.md`
- Modify: `.env.example`

**主要工作：**

- [x] 按 `docs/00-mvp.md` 逐项执行案例 A-E。
- [x] 记录每个案例的实际输出、trace 和耗时。
- [x] 确认回答不包含虚构 PMID、DOI 或 accession。
- [x] 确认追问翻译不复用错误文献，不重新检索。
- [x] 确认超时和限流场景能明确报告。
- [x] 检查 `.env`、日志和截图没有泄露 API Key。
- [x] 更新 README 中的启动、测试和目录说明。
- [x] 运行 `python -m pytest -v`。
- [x] 运行 `python -m pip check`。
- [x] 完成发布清单。

**验证命令：**

```powershell
python -m pytest -v
python -m pip check
streamlit run src/bioinsight/ui/streamlit_app.py
```

**预期产出：**

- 可演示的 MVP；
- 验收记录；
- 发布清单；
- 完整运行文档。

---

### T18：Web 前端迁移（后续阶段）

**目标：** 在 MVP 稳定后，将 Streamlit 替换为正式 Web 前端。

**前置依赖：** T17。

**涉及文件：**

- Create: `web/package.json`
- Create: `web/src/app/page.tsx`
- Create: `web/src/components/ChatPanel.tsx`
- Create: `web/src/components/EvidencePanel.tsx`
- Create: `web/src/lib/api.ts`
- Modify: `docs/01-architecture.md`

**主要工作：**

- [ ] 冻结现有 FastAPI 接口契约。
- [ ] 创建 Next.js 或 React 前端工程。
- [ ] 实现聊天面板、文献卡片、序列下载和 trace 面板。
- [ ] 通过环境变量配置 API 地址，不把密钥放入前端。
- [ ] 添加认证、CORS 和 HTTPS 配置。
- [ ] 保留 Streamlit 作为内部调试界面或删除。
- [ ] 更新部署文档。

**预期产出：**

- 正式 Web 前端；
- 与 FastAPI 的稳定集成；
- 可部署的演示环境。

---

## 6. 全局完成标准

- 用户可以用自然语言完成文献检索和序列获取；
- 多轮追问可复用上一轮上下文；
- 工具参数符合 JSON Schema；
- 网络错误和模型格式错误不会导致进程崩溃；
- 所有回答都能追溯到真实 PMID、DOI 或 accession；
- 长序列保存在 artifact 中，不进入 LLM 上下文；
- 日志包含 trace_id、工具输入输出摘要、延迟、错误码和 token 使用；
- 验收案例 A-E 全部通过；
- `pytest`、`pip check` 和 Streamlit 冒烟测试均通过。

## 7. 执行顺序建议

严格按以下顺序推进：

```text
T00
  -> T01
  -> T02
  -> T03
  -> T04
  -> T05
  -> T06
  -> T07
  -> T08
  -> T09
  -> T10
  -> T11
  -> T12
  -> T13
  -> T14
  -> T15
  -> T16
  -> T17
  -> T18（后续 Web 阶段）
```

每个任务完成后执行对应测试、更新文档并提交一次 Git commit。若某任务出现版本兼容性问题，先按 T00 的切换条件判断，再决定是否迁移到 Python 3.12。
