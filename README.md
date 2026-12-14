# BioInsight

基于大模型 API 的生物医学文献与 NCBI RefSeq 序列检索 Agent。

许可证：[MIT](LICENSE)

## 下载桌面版

普通用户不需要安装 Python 或 Node，直接从 [Releases](https://github.com/Yzh-lucky/BioInsight/releases) 下载对应安装包：

| 平台 | 文件 |
| --- | --- |
| Windows 10/11（x64） | `BioInsight-Setup-<版本>-x64.exe` |
| macOS（Apple Silicon） | `BioInsight-<版本>-arm64.dmg` |

Intel Mac 暂无预构建包，可按下方「本地构建」自行打包。

安装包未做代码签名，系统会出现安全提示：

- Windows：SmartScreen 显示「Windows 已保护你的电脑」→ 点「更多信息」→「仍要运行」。
- macOS：若提示「已损坏，无法打开」，在终端执行 `xattr -cr /Applications/BioInsight.app`，
  或到「系统设置 → 隐私与安全性」中点击「仍要打开」。

首次启动会打开设置页，需要填写 LLM 接口地址、模型名称、API Key 与 NCBI 联系邮箱。
配置只保存在本机用户目录，不会上传：

- Windows：`%APPDATA%\BioInsight\`
- macOS：`~/Library/Application Support/BioInsight/`

卸载应用不会删除该目录，需要彻底清理时手动删除。

## 当前状态

MVP `0.1.0` 已完成并通过案例 A-E 验收，包含：

- 自然语言意图解析与受注册表约束的任务规划
- PubMed 文献检索、详情与摘要
- NCBI 基因解析与 canonical cDNA 序列获取
- 多轮上下文、指代解析和物种切换
- 带 PMID、DOI、accession 和检索时间的证据回答
- 工具重试、统一错误、SQLite 任务与 trace 记录
- FastAPI HTTP 服务、Electron 桌面应用与 Streamlit 演示界面

验收记录见 `docs/release-checklist.md`，离线评测见 `docs/evaluation-report.md`。

## 技术栈

- Python 3.12+（当前验证版本 Python 3.14.8）
- FastAPI、Pydantic、httpx、OpenAI-compatible SDK
- SQLAlchemy、SQLite
- Electron（桌面外壳）、PyInstaller（后端打包）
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

## 打包桌面应用（Windows / macOS）

桌面版由 Electron 外壳与内置 Python 后端组成：外壳启动后拉起本地后端
（`bioinsight.desktop_server`，只监听 `127.0.0.1` 的随机端口），健康检查通过后加载工作台页面。
首次启动会打开设置窗口，把模型与 NCBI 配置写入系统用户数据目录；数据库与 artifact 也落在该目录，
不依赖启动时的当前工作目录。

- Windows：`%APPDATA%\BioInsight\`（配置 `.env`、`logs\sidecar.log`、`bioinsight.db`）
- macOS：`~/Library/Application Support/BioInsight/`

### 开发模式运行

```powershell
# 首次准备 Python 环境
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"

cd desktop
npm install
npm start
```

### 本地构建

```powershell
# 1. 打包后端（产出 dist\bioinsight-sidecar）
.\.venv\Scripts\python.exe -m PyInstaller packaging\sidecar.spec --noconfirm --clean

# 2. 打包安装包
cd desktop
npm run build:win   # Windows → desktop\release\BioInsight-Setup-*.exe
npm run build:mac   # macOS → desktop\release\BioInsight-<版本>-<arch>.dmg
```

macOS 包必须在 macOS 上构建（PyInstaller 与 electron-builder 都不支持交叉编译），
`npm run build:mac` 产出当前机器架构的 dmg；安装包图标取 `desktop/build/icon.png`（512×512）。

### 自动发布

`.github/workflows/release-desktop.yml` 在推送 `v*` tag 时构建 Windows 与 macOS：

| Runner | 产物 |
| --- | --- |
| windows-latest | `BioInsight-Setup-<版本>-x64.exe` |
| macos-latest | `BioInsight-<版本>-arm64.dmg` |

两个平台各自独立发布：Windows 构建完成即创建 Release 并上传 exe，macOS 成功后追加 dmg，
互不阻塞。macOS runner 排队或失败不会影响 Windows 下载。

发版流程：同时修改 `pyproject.toml` 与 `desktop/package.json` 的版本号 → 提交 →
`git tag v0.1.1` → `git push origin v0.1.1`。工作流会校验 tag 与 `desktop/package.json`
的版本是否一致，不一致直接失败。

当前未配置代码签名与公证，对外分发前建议补 Apple Developer ID 与 Windows 代码签名证书。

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
  desktop_server.py 桌面版后端入口（打印就绪端口）
desktop/          Electron 外壳、首启设置页与安装包配置
packaging/
  sidecar.spec    PyInstaller 后端打包脚本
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
.github/
  workflows/release-desktop.yml 打 tag 自动构建三平台安装包并发布 Release
LICENSE          MIT 许可证
```

## 已知限制

- MVP 针对单机演示，SQLite 和单应用数据库会话不适合高并发部署。
- 当前仅支持 human、mouse 和 cDNA RefSeq transcript。
- 外部 API 延迟、限流和服务可用性会影响单轮耗时。
- 离线评测报告使用确定性 fixture，不代表真实外网延迟。
- 桌面安装包未做代码签名与公证，需要用户手动放行系统安全提示。

## 隐私与合规

- 模型与 NCBI 凭据只保存在本机用户数据目录，应用不含统计或遥测，不会上传任何使用数据。
- 文献与序列请求直接发往 PubMed E-utilities 与 NCBI，请遵守其使用政策：填写真实联系邮箱，
  控制调用频率，NCBI API Key 可选但建议配置。
- 模型调用产生的费用由使用者自己的 API Key 承担。
- 依赖许可：Electron/Chromium 的许可证随安装包附带（`LICENSES.chromium.html`），Python 依赖
  均为宽松开源协议（MIT / BSD / Apache-2.0）。
- 本项目不提供医学建议，检索结果需自行核对原始文献。

## 许可证

[MIT](LICENSE) © 2026 Yzh-lucky