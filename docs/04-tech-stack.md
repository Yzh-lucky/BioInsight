# BioInsight 技术选型

> 文档版本：v1.0  
> 更新时间：2026-11-30  
> 适用范围：BioInsight MVP 及后续 Web 化阶段

## 1. 文档目的

本文档记录 BioInsight 在 MVP 阶段的技术选型、选择理由、备选方案、风险和版本切换条件，作为后续开发、代码评审和部署的基础依据。

## 2. 项目约束

BioInsight 第一版的目标是构建一个生物医学文献/数据检索 Agent，而不是通用自主 Agent。选型需要满足以下约束：

- 用户使用自然语言提出生物医学任务；
- 支持 PubMed 文献检索和 NCBI 序列获取；
- 支持多轮对话和基于上一轮结果的追问；
- LLM 可以生成计划和工具参数，但工具执行必须受控；
- 所有文献、序列和引用信息必须可追溯；
- 工具调用失败时能够有限重试，不导致进程崩溃；
- MVP 先本地运行，后续再迁移到 Web 前端；
- API Key 只能在服务端使用；
- 项目需要可测试、可调试、可演示。

## 3. 选型原则

### 3.1 有界自主

LLM 负责理解、规划和生成，不直接负责网络请求、无限循环、状态一致性或权限控制。任务执行由外层状态机负责。

### 3.2 先稳定，再智能

优先保证工具参数、错误处理、状态管理和证据引用稳定，再考虑复杂 Agent 框架、多 Agent 协作和高级 RAG。

### 3.3 低运维成本

MVP 尽量使用单机可运行的技术，减少数据库、消息队列、向量库和容器编排的复杂度。

### 3.4 可迁移

当前使用 SQLite、本地文件系统和 Streamlit，但接口设计要允许后续替换为 PostgreSQL、对象存储和 React/Next.js。

### 3.5 可追溯

每次工具调用、模型调用、重试和最终回答都要能关联到 trace_id、session_id 和 task_id。

## 4. 技术栈总览

| 层级 | 选型 | 当前状态 | 说明 |
|---|---|---|---|
| 编程语言 | Python 3.14.8 | 首选 | 使用当前已安装版本 |
| Python 备用版本 | Python 3.12 | 条件启用 | 仅在 3.14 出现依赖兼容问题时切换 |
| 包管理与虚拟环境 | `venv` + `pip` | 采用 | 当前环境已存在 `.venv` |
| Web 后端 | FastAPI | 采用 | 类型友好、OpenAPI 自动生成 |
| ASGI Server | Uvicorn | 采用 | 本地开发和部署均可使用 |
| 数据校验 | Pydantic v2 | 采用 | 领域模型和工具参数校验 |
| 配置管理 | pydantic-settings | 采用 | 从 `.env` 和环境变量读取配置 |
| HTTP 客户端 | httpx | 采用 | 异步请求、超时和 mock transport |
| LLM SDK | `openai` Python SDK | 采用 | 通过 OpenAI-compatible 接口访问 DeepSeek |
| LLM 模型 | DeepSeek V4 Flash | 采用 | 配置标识暂定为 `deepseek-v4-flash` |
| Agent 编排 | 自定义有界状态机 | 采用 | 不引入 LangGraph，控制复杂度 |
| 文献数据源 | PubMed E-utilities | 采用 | 使用 PMID 生态 |
| 序列数据源 | NCBI E-utilities | 采用 | 获取 Gene 和 RefSeq 序列 |
| ORM | SQLAlchemy 2.x | 采用 | 会话、任务、工具调用持久化 |
| 数据库 | SQLite | 采用 | MVP 本地开发 |
| Artifact 存储 | 本地文件系统 | 采用 | FASTA 等长内容不进入 LLM 上下文 |
| 重试 | tenacity | 采用 | 超时、429、5xx 的有限重试 |
| UI | Streamlit | 采用 | MVP 聊天和结果展示 |
| 后续前端 | React / Next.js | 后续 | MVP 稳定后替换 Streamlit |
| 测试 | pytest + pytest-asyncio | 采用 | 单元、集成和验收测试 |
| HTTP Mock | `httpx.MockTransport` | 采用 | 不依赖真实网络 |
| 代码质量 | Ruff + mypy | 采用 | 格式、lint 和类型检查 |
| 日志 | Python `logging` + contextvars | 采用 | 结构化字段和 trace 关联 |
| 部署 | 本地运行 | MVP 采用 | 后续再引入 Docker 和云部署 |

## 5. 详细选型

### 5.1 Python 版本

**选择：优先使用 Python 3.14.8，Python 3.12 作为兼容性备用版本。**

选择理由：

- 用户机器当前已安装 Python 3.14.8；
- 现有 `.venv` 已基于 Python 3.14.8 创建；
- 避免为了统一版本而增加额外安装和维护成本；
- `pyproject.toml` 已允许 `Python >=3.12`；
- Ruff 的目标版本暂设为 `py312`，保持代码兼容 3.12。

切换 Python 3.12 的条件：

1. `python -m pip install -e ".[dev]"` 因依赖无 3.14 wheel 而失败；
2. 核心依赖在 3.14 下导入失败，且定位到依赖本身；
3. 测试或运行出现可复现的 3.14 专属崩溃；
4. 依赖明确声明不支持 Python 3.14。

以下情况不切换：

- 网络访问失败；
- API Key 缺失；
- DeepSeek、PubMed 或 NCBI 服务端错误；
- 项目代码逻辑错误；
- 测试断言错误。

切换步骤：

```powershell
py -3.12 -m venv .venv-312
.\.venv-312\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m pytest
```

切换后需要更新：

- `README.md`；
- 开发计划文档；
- CI 的 Python 版本；
- `docs/environment.md` 的版本决策记录。

### 5.2 FastAPI + Uvicorn

**选择：FastAPI 作为后端框架，Uvicorn 作为 ASGI Server。**

选择理由：

- 与 Pydantic v2 集成良好；
- 适合定义请求、响应和工具 Schema；
- 自动生成 OpenAPI 文档，方便 Streamlit 和后续 Web 前端联调；
- 支持异步 HTTP 请求和长任务扩展；
- 比 Flask 更适合类型驱动和 API-first 的项目。

暂不选择：

- Flask：生态成熟，但类型和自动文档能力弱于 FastAPI；
- Django：功能完整，但对当前 MVP 过重；
- 直接使用 CLI：可以快速验证，但不适合后续 Web 前端和任务追踪。

### 5.3 Pydantic v2 + pydantic-settings

**选择：Pydantic v2 负责领域模型和工具参数，pydantic-settings 负责环境配置。**

选择理由：

- 可以对 LLM 生成的工具参数进行严格校验；
- 可以定义 `TaskState`、`ToolResult`、`LiteratureArticle` 等领域模型；
- 可以从 `.env` 和系统环境变量读取配置；
- 与 FastAPI、OpenAPI、mypy 兼容性较好。

约束：

- 工具输入禁止未知字段；
- 所有外部数据在进入领域层前先转换为 Pydantic 模型；
- 配置中的 API Key 不参与日志序列化；
- 不把数据库 ORM 对象直接返回给 LLM。

### 5.4 httpx + tenacity

**选择：httpx 作为统一 HTTP 客户端，tenacity 负责有限重试。**

选择理由：

- httpx 支持同步和异步请求；
- 支持显式 timeout；
- 支持 `MockTransport`，便于离线测试；
- tenacity 可以统一处理超时、429 和 5xx。

重试策略：

- 只对网络超时、429、5xx 重试；
- 最大重试次数来自 `TOOL_MAX_RETRIES`；
- 使用指数退避和随机抖动；
- 参数错误、权限错误和 4xx 不重试；
- 达到上限后返回结构化错误，不继续无限循环。

### 5.5 DeepSeek V4 Flash + OpenAI-compatible SDK

**选择：使用 `openai` Python SDK 访问 DeepSeek OpenAI-compatible API。**

配置项：

```text
LLM_PROVIDER=deepseek
LLM_BASE_URL=实际 API 地址
LLM_MODEL=deepseek-v4-flash
LLM_API_KEY=实际密钥
```

注意事项：

- 不同平台的模型标识可能不同，必须以实际 API 返回支持的 model ID 为准；
- 如果平台不支持原生 function calling，则采用“模型输出 JSON + 服务端 Pydantic 校验”的方案；
- LLM 网关必须统一处理超时、重试、token 统计和非法 JSON；
- 模型只负责生成计划和答案，不直接访问外部网络；
- 不记录模型私有思维链，只记录决策摘要和工具轨迹。

### 5.6 自定义有界状态机，不引入 LangGraph

**选择：MVP 使用自定义 Python 状态机，不引入 LangGraph、AutoGen 或多 Agent 框架。**

选择理由：

- 当前只有 PubMed、NCBI 基因解析和 NCBI 序列获取等少量工具；
- 有界状态机更容易测试、调试和解释；
- 可以精确控制最大步数、重试、失败恢复和状态持久化；
- 避免框架学习成本和隐式行为；
- 后续如果需要复杂分支、暂停恢复或人工审核，再引入 LangGraph。

可以考虑迁移到 LangGraph 的条件：

- 工具数量明显增加；
- 需要可恢复的中断/继续执行；
- 需要复杂条件分支和并行子任务；
- 需要人工审批节点；
- 需要可视化工作流和 checkpoint；
- 单个状态机文件已经难以维护。

### 5.7 PubMed E-utilities

**选择：PubMed E-utilities 作为第一版文献数据源。**

选择理由：

- 与 PMID 生态直接对应；
- 适合检索、获取元数据和摘要；
- 可以用 NCBI API Key 和 `email` 参数标识调用方；
- 后续可以增加 Europe PMC 做补充，但不作为第一版依赖。

第一版工具：

- `search_literature`：`esearch.fcgi`，返回 PMID；
- `get_article_details`：获取标题、摘要、期刊、日期和 DOI。

注意事项：

- 需要处理限流和空结果；
- 摘要可能缺失；
- 不能由模型生成 PMID；
- 最终引用必须来自工具返回结果。

### 5.8 NCBI E-utilities

**选择：NCBI E-utilities 作为第一版基因和序列数据源。**

第一版能力：

- 基因符号 + 物种解析为 NCBI Gene ID；
- 根据 Gene ID 获取 RefSeq transcript；
- 下载 FASTA 并保存为 artifact；
- 返回 accession、长度、来源 URL、checksum 和检索时间。

注意事项：

- 基因符号可能跨物种重复；
- 多转录本时需要明确选择规则；
- 第一版不承诺覆盖所有物种；
- 完整序列不进入 LLM 上下文，只返回元数据和 artifact 路径。

### 5.9 SQLAlchemy + SQLite

**选择：SQLAlchemy 2.x + SQLite 作为 MVP 持久化方案。**

存储对象：

- Session；
- Message；
- Task；
- TaskStep；
- ToolCall；
- LLMUsage；
- ArtifactMetadata。

选择理由：

- 零运维，适合本地开发；
- 支持后续迁移到 PostgreSQL；
- ORM 模型和领域模型分离，避免 API 层直接暴露数据库结构。

后续迁移条件：

- 多用户并发；
- 需要远程部署；
- 需要更复杂的查询和审计；
- SQLite 无法满足并发写入或备份要求。

迁移方向：PostgreSQL，优先保持仓储接口不变。

### 5.10 本地文件系统 Artifact

**选择：FASTA、报告快照和大型工具输出保存为本地 artifact。**

选择理由：

- 避免大序列占用 LLM token；
- 便于下载、校验和复现；
- 可以记录 checksum、来源 URL 和检索时间；
- 后续可平滑迁移到 S3/MinIO。

约束：

- Artifact 路径必须限制在 `ARTIFACT_DIR` 内；
- 文件名不能直接使用用户输入；
- 读取和删除前必须校验解析后的绝对路径；
- 不在日志中写入完整序列内容。

### 5.11 Streamlit

**选择：Streamlit 作为 MVP 演示界面。**

选择理由：

- 开发速度快；
- 适合聊天式交互和结果展示；
- 可以直接调用 FastAPI；
- 方便展示文献卡片、序列元数据和 trace。

后续迁移：

- 正式 Web 阶段使用 React 或 Next.js；
- Streamlit 保留为内部调试界面；
- 前端不能保存 API Key；
- 前端通过后端 API 访问 Agent。

### 5.12 测试与质量

**选择：pytest、pytest-asyncio、httpx.MockTransport、Ruff 和 mypy。**

测试分层：

- 单元测试：模型、配置、工具解析、错误转换；
- 集成测试：工具执行器、Agent Runtime、FastAPI；
- 验收测试：案例 A-E；
- 失败注入：超时、429、非法 JSON、空结果、最大步数。

不依赖真实网络的要求：

- 使用 fixture 保存 PubMed/NCBI 响应；
- 使用 `httpx.MockTransport` 模拟 HTTP；
- 使用 fake LLM 和 fake tool 测试状态机；
- 真实 API 测试作为手动 smoke test，不进入默认 CI。

### 5.13 日志与追踪

**选择：Python 标准 `logging` + `contextvars` + 结构化字段。**

必须记录：

```text
trace_id
session_id
task_id
step
tool_name
tool_input
tool_output_summary
latency_ms
error_code
retry_count
token_usage
model_name
retrieved_at
```

不记录：

- 完整 API Key；
- 完整用户隐私数据；
- 完整长序列；
- 模型私有思维链。

后续可增加 OpenTelemetry 或 Langfuse，但不作为 MVP 前置条件。

## 6. 外部依赖与配置

### 6.1 必需配置

```text
LLM_PROVIDER=deepseek
LLM_BASE_URL=实际 API 地址
LLM_MODEL=deepseek-v4-flash
LLM_API_KEY=实际密钥
NCBI_EMAIL=实际邮箱
```

### 6.2 建议配置

```text
NCBI_API_KEY=实际密钥
NCBI_TOOL=bioinsight
DATABASE_URL=sqlite:///./data/bioinsight.db
ARTIFACT_DIR=./data/artifacts
LOG_LEVEL=INFO
```

### 6.3 Agent 限制

```text
AGENT_MAX_STEPS=12
TOOL_MAX_RETRIES=2
LLM_MAX_RETRIES=2
LLM_TIMEOUT_SECONDS=60
```

## 7. 备选方案对比

| 领域 | 当前选择 | 备选方案 | 不选原因 |
|---|---|---|---|
| Agent 编排 | 自定义有界状态机 | LangGraph | 当前工具少，先降低复杂度 |
| 后端 | FastAPI | Flask / Django | Flask 类型能力弱，Django 过重 |
| 文献源 | PubMed E-utilities | Europe PMC | 第一版优先 PMID 生态 |
| 序列源 | NCBI E-utilities | Ensembl REST | 用户已选择 NCBI，且与基因 ID 衔接 |
| 数据库 | SQLite | PostgreSQL | MVP 本地运行，先降低运维成本 |
| Artifact | 本地文件 | S3 / MinIO | MVP 单机部署，先简化 |
| UI | Streamlit | React / Next.js | MVP 先验证 Agent，后续再 Web 化 |
| RAG | 暂不引入 | 向量数据库 | 当前主要是 API 检索，不是文档知识库 |
| 多 Agent | 暂不引入 | AutoGen / CrewAI | 当前任务链短，单状态机足够 |
| 结构化输出 | Pydantic 校验 | 纯 JSON 字符串解析 | Pydantic 错误信息更适合重试 |

## 8. 风险与应对

| 风险 | 影响 | 应对 |
|---|---|---|
| Python 3.14 依赖不兼容 | 无法安装或运行 | 执行 T00 导入测试；必要时切换 3.12 |
| DeepSeek 模型标识不匹配 | API 调用失败 | 从实际供应商文档确认 model ID |
| LLM 生成非法 JSON | 工具调用失败 | Pydantic 校验 + 有限重试 + 错误反馈 |
| PubMed/NCBI 限流 | 检索失败 | API Key、指数退避、错误分类 |
| 基因名跨物种歧义 | 结果错误 | 实体解析、默认 human、要求澄清 |
| 多转录本选择错误 | 序列不符合预期 | 明确 transcript 选择规则并返回 accession |
| 引用幻觉 | 生物医学信息不可信 | PMID/DOI/accession 只允许来自工具结果 |
| 长序列进入上下文 | token 消耗和错误 | Artifact 存储，只返回元数据 |
| Prompt injection | 工具输出被当成指令 | 将文献内容视为不可信数据 |
| 网络不可用 | 无法开发/测试外部 API | fixture + MockTransport，真实 API 作为 smoke test |

## 9. 版本与依赖管理

- `pyproject.toml` 作为依赖声明入口；
- 本地使用 `.venv` 隔离环境；
- 依赖安装后执行 `python -m pip check`；
- 提交前执行 `pytest`、`ruff check` 和 `mypy`；
- MVP 稳定后生成 lock 文件或固定版本范围；
- 不把 `.env`、`.idea`、`.venv`、日志和 artifact 提交到 Git；
- 依赖升级必须重新运行完整测试。

## 10. 开发前技术检查清单

- [ ] Python 3.14.8 可以运行；
- [ ] `.venv` 可以激活；
- [ ] `python -m pip install -e ".[dev]"` 成功；
- [ ] FastAPI、Pydantic、httpx、openai、tenacity、SQLAlchemy、Streamlit 可导入；
- [ ] `.env` 已配置 LLM 和 NCBI 参数；
- [ ] DeepSeek API 可以完成一次最小调用；
- [ ] PubMed 可以返回真实 PMID；
- [ ] NCBI 可以返回 Gene ID 和 FASTA；
- [ ] `pytest` 和 `pip check` 通过。

## 11. 结论

BioInsight MVP 采用“Python 3.14 优先、FastAPI + Pydantic + httpx + SQLAlchemy/SQLite + Streamlit 的轻量技术栈”，Agent 使用自定义有界状态机，LLM 通过 OpenAI-compatible SDK 访问 DeepSeek，文献和序列分别使用 PubMed 与 NCBI。

该方案的核心取舍是：**不在第一阶段引入多 Agent、向量数据库、复杂工作流框架和公网部署**，先把工具可靠性、任务状态、证据引用和错误恢复做稳，再向正式 Web 产品演进。