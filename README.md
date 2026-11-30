# BioInsight

基于大模型 API 的生物医学文献/数据检索 Agent。

## 当前阶段

已完成单轮 Agent、多轮上下文、证据回答生成和 FastAPI 服务层；Streamlit 演示界面尚待接入。

## 第一版范围

- 自然语言输入
- PubMed 文献检索
- PMID、标题、摘要、期刊、日期获取
- NCBI 人类基因标准序列获取
- 多轮对话与结构化任务状态
- 工具调用失败后的有限重试
- 回答带来源和检索时间
- Streamlit 演示界面

## 非目标

- 多 Agent 协作
- PDF 全文和补充材料自动抽取
- 任意 URL 或任意代码执行
- 临床诊断建议
- 无限自主循环

## 技术栈

- Python 3.12+（优先使用当前 Python 3.14.8）
- FastAPI
- Pydantic
- httpx
- SQLite
- Streamlit
- pytest

## 环境准备

1. 优先使用当前 Python 3.14.8；如果依赖安装或运行出现明确的 3.14 兼容性问题，再切换到 Python 3.12。
2. 复制 `.env.example` 为 `.env`。
3. 在 `.env` 中配置 LLM 和 NCBI 凭据。不要把 `.env` 提交到 Git。
4. 安装依赖并运行测试。

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
pytest
```

## 运行 API

```powershell
.\.venv\Scripts\python.exe -m uvicorn bioinsight.main:app --reload
```

启动后可访问：

- OpenAPI 文档：`http://127.0.0.1:8000/docs`
- 健康检查：`http://127.0.0.1:8000/health`

### Streamlit 演示界面

```powershell
$env:BIOINSIGHT_API_URL = "http://127.0.0.1:8000"
.\.venv\Scripts\python.exe -m streamlit run src/bioinsight/ui/streamlit_app.py
```

界面默认地址为 `http://127.0.0.1:8501`，完整演示步骤见 `docs/demo.md`。

## 文档

- `docs/00-mvp.md`：范围与验收标准
- `docs/01-architecture.md`：模块和任务流程
- `docs/02-tool-contracts.md`：工具输入输出协议
- `docs/03-evaluation.md`：验收与回归案例
- `docs/04-tech-stack.md`：技术选型与版本策略
- `docs/environment.md`：当前环境检测报告
- `docs/superpowers/plans/2026-11-30-bioinsight-mvp.md`：开发任务清单