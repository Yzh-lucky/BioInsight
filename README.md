# BioInsight

基于大模型 API 的生物医学文献与 NCBI RefSeq 序列检索 Agent。

## 当前状态

MVP `0.1.0` 已完成并通过案例 A-E 验收，包含：

- 自然语言意图解析与受注册表约束的任务规划
- PubMed 文献检索、详情与摘要
- NCBI 基因解析与 canonical cDNA 序列获取
- 多轮上下文、指代解析和物种切换
- 带 PMID、DOI、accession 和检索时间的证据回答
- 工具重试、统一错误、SQLite 任务与 trace 记录
- FastAPI HTTP 服务和 Streamlit 演示界面

验收记录见 `docs/release-checklist.md`，离线评测见 `docs/evaluation-report.md`。

## 技术栈

- Python 3.12+（当前验证版本 Python 3.14.8）
- FastAPI、Pydantic、httpx、OpenAI-compatible SDK
- SQLAlchemy、SQLite
- Streamlit
- pytest、Ruff、mypy

## 环境准备

1. 复制 `.env.example` 为 `.env`。
2. 配置 `LLM_BASE_URL`、`LLM_MODEL`、`LLM_API_KEY`、`NCBI_EMAIL`；NCBI API Key 可选但建议配置。
3. 不要把 `.env` 提交到 Git，也不要在日志、截图或聊天中暴露密钥。

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
```

## 测试与检查

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check src tests scripts
.\.venv\Scripts\python.exe -m mypy src scripts
.\.venv\Scripts\python.exe -m pip check
```

离线可重复评测：

```powershell
.\.venv\Scripts\python.exe scripts/evaluate.py --output docs/evaluation-report.md
```

人工功能验收样例见 [docs/05-agent-functional-test.md](docs/05-agent-functional-test.md)，包含 API/UI 操作步骤、正向与多轮样例、失败注入和结果记录模板。

## 运行 API

```powershell
.\.venv\Scripts\python.exe -m uvicorn bioinsight.main:app --reload
```

- 桌面工作台：`http://127.0.0.1:8000/app/`
- OpenAPI 文档：`http://127.0.0.1:8000/docs`
- 健康检查：`http://127.0.0.1:8000/health`

桌面工作台直接由 FastAPI 同源提供，包含真实会话创建、消息发送、证据检查器、Trace 和 FASTA 下载。

## 运行 Streamlit 演示界面

```powershell
$env:BIOINSIGHT_API_URL = "http://127.0.0.1:8000"
.\.venv\Scripts\python.exe -m streamlit run src/bioinsight/ui/streamlit_app.py
```

界面默认地址为 `http://127.0.0.1:8501`，演示与冒烟步骤见 `docs/demo.md`。

## 目录结构

```text
src/bioinsight/
  agent/          意图、规划、上下文、运行时、回答生成
  api/            FastAPI 应用、路由与请求/响应模型
  core/           统一错误码与异常
  domain/         领域模型和状态枚举
  llm/            OpenAI-compatible 网关
  observability/  结构化日志
  storage/        SQLite 仓储与 artifact
  tools/          PubMed、NCBI Gene、NCBI Sequence
  ui/             桌面工作台与 Streamlit 演示界面
  config.py       环境配置
  main.py         FastAPI 入口
scripts/
  evaluate.py     离线评测与报告生成
tests/
  unit/           单元测试
  integration/    API、Agent、多轮与失败注入测试
docs/
  00-mvp.md           范围与验收标准
  01-architecture.md  架构
  02-tool-contracts.md 工具与数据契约
  03-evaluation.md    评测案例
  04-tech-stack.md    技术选型
  demo.md             演示与 UI 冒烟清单
  05-agent-functional-test.md Agent 功能样例测试
  release-checklist.md MVP 发布清单
  evaluation-report.md 自动生成评测报告
```

## 已知限制

- MVP 针对单机演示，SQLite 和单应用数据库会话不适合高并发部署。
- 当前仅支持 human、mouse 和 cDNA RefSeq transcript。
- 外部 API 延迟、限流和服务可用性会影响单轮耗时。
- 离线评测报告使用确定性 fixture，不代表真实外网延迟。