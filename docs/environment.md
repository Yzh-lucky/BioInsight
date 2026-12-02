# BioInsight 环境检测报告

> 检测时间：2026-11-30  
> 检测环境：Windows / PowerShell / `D:\Programs\BioInsight`  
> 检测结论：核心开发依赖已就绪，SQLite 可用；默认沙箱禁止网络，经批准的 PyPI 安装验证成功。

## 1. 当前可用

| 项目 | 检测结果 | 结论 |
|---|---|---|
| Python | 3.14.8 | 可用，继续作为首选版本 |
| 虚拟环境 | `.venv` | 已存在且可用 |
| SQLite | Python `sqlite3` 3.50.4 | 可用 |
| SQLite 读写 | 建表、插入、查询成功 | 通过 |
| SQLite JSON 函数 | 可用 | 通过 |
| FastAPI | 0.165.0 | 已安装 |
| Uvicorn | 0.55.0 | 已安装 |
| Pydantic | 2.14.4 | 已安装 |
| pydantic-settings | 2.16.3 | 已安装 |
| httpx | 0.29.0 | 已安装 |
| openai | 3.60.0 | 已安装 |
| tenacity | 9.2.1 | 已安装 |
| SQLAlchemy | 2.1.9 | 已安装 |
| Streamlit | 1.67.0 | 已安装 |
| pytest | 9.2.0 | 已安装 |
| pytest-asyncio | 1.5.0 | 已安装 |
| Ruff | 0.17.6 | 已安装 |
| mypy | 2.4.1 | 已安装 |
| Git | 2.46.0 | 可用 |
| Node.js | 22.23.0 | 可用，后续 Web 阶段使用 |
| npm | 10.9.8 | 可用，后续 Web 阶段使用 |
| Docker | 29.1.3 | 已安装，MVP 当前不依赖 |

## 2. 配置状态

`.env` 中以下配置项均已填写：

```text
LLM_PROVIDER=SET
LLM_BASE_URL=SET
LLM_MODEL=SET
LLM_API_KEY=SET
NCBI_EMAIL=SET
NCBI_API_KEY=SET
DATABASE_URL=SET
ARTIFACT_DIR=SET
```

本报告不展示具体密钥内容。

## 3. 自动验证结果

已新增环境冒烟测试：

`tests/unit/test_environment.py`

测试内容：

- 13 个核心依赖可以导入；
- SQLite 可以创建数据库、建表、插入和查询（使用内存数据库，避免依赖受沙箱限制的系统临时目录）。

执行命令：

```powershell
.\.venv\Scripts\python.exe -m pytest tests/unit/test_environment.py -v
```

结果：

```text
14 passed in 1.23s
```

`pip check` 结果：

```text
No broken requirements found.
```

说明：由于准备工作已预装依赖，计划中“最初因依赖未安装而失败”的步骤无法复现，改为直接验证安装后的可用性。首次 `pip install -e ".[dev]"` 在默认沙箱中因 PyPI 网络限制失败；经授权联网重试后成功，因此未触发 Python 3.12 切换。

## 4. 数据目录

以下目录已存在：

```text
data/
data/artifacts/
```

`.gitignore` 已忽略：

```text
data/*.db
data/artifacts/*
```

并保留：

```text
data/artifacts/.gitkeep
```

## 5. 仍存在的限制

### 5.1 外部网络

默认沙箱禁止外部 HTTPS 连接，首次 `pip install -e ".[dev]"` 因无法访问 PyPI 失败；经授权联网重试后，构建依赖与 editable 安装成功。

DeepSeek API 和 NCBI E-utilities 的真实请求尚未执行，仍需在可联网终端或授权后的环境中验证。

### 5.2 可选工具

以下工具未安装，但不阻塞项目：

- `sqlite3` 命令行工具；
- `uv`。

当前项目使用 Python 内置 SQLite 和 `venv + pip`，因此不需要立即安装它们。

### 5.3 尚未实现的项目代码

当前完成的是环境与基础设施验证，以下模块尚未开始实现：

- 配置和日志模块；
- 领域模型；
- SQLite 仓储；
- LLM 网关；
- PubMed 工具；
- NCBI 工具；
- Agent 状态机；
- FastAPI 接口；
- Streamlit 界面。

## 6. 当前结论

环境层面已经满足开始 T01 开发的条件：

- Python 3.14.8 可用；
- 核心依赖全部安装；
- `.env` 已配置；
- SQLite 已验证；
- 环境冒烟测试通过；
- 数据目录已创建。

下一步应实现 `src/bioinsight/config.py`、统一错误模型和结构化日志，然后依次进入领域模型、仓储和外部工具开发。
