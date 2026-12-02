# BioInsight 演示与 UI 冒烟清单

## 启动

终端 1：

```powershell
.\.venv\Scripts\python.exe -m uvicorn bioinsight.main:app --reload
```

终端 2：

```powershell
$env:BIOINSIGHT_API_URL = "http://127.0.0.1:8000"
.\.venv\Scripts\python.exe -m streamlit run src/bioinsight/ui/streamlit_app.py
```

Streamlit 默认地址为 `http://127.0.0.1:8501`。前端只连接 BioInsight API，
不读取、不显示、不保存模型或 NCBI 凭据。

## UI 冒烟检查清单

- [x] 页面可启动，侧边栏显示 API 地址且不显示任何凭据。
- [x] 页面自动创建会话，或点击“新建会话”后会话状态被重置。
- [x] 输入“查询人类 TP53 的最新文献并获取规范转录本序列”后消息成功发送。
- [x] 回答区域显示带 PMID、DOI、accession 和检索时间的引用。
- [x] 文献卡片显示标题、PMID、期刊、DOI 和摘要可用状态。
- [x] 序列卡片显示 accession、长度、物种、来源和检索时间。
- [x] 点击“下载 FASTA”可获得序列文件。
- [x] “调试 Trace”默认折叠；点击加载后可查看步骤、工具调用和 token 使用。
- [x] 追问“把刚才那篇文献的摘要翻译成中文”不需要重新检索文献。
- [x] 歧义追问会显示澄清问题，而不是猜测实体。
- [x] 工具失败或 API 不可用时显示错误码和可理解信息，不显示堆栈或凭据。

## 演示案例

### 复杂单轮

```text
查询人类 TP53 的最新文献，并获取规范转录本序列。
```

预期：至少返回一条真实文献记录，展示摘要状态，并返回 RefSeq accession、
序列长度和可下载 artifact。

### 多轮追问

```text
把第一篇文献的摘要翻译成中文。
```

预期：复用上一轮已保存的摘要，不重新执行 PubMed 文献检索。

### 物种切换

```text
换成小鼠的同源基因再查一下。
```

预期：保留上一轮基因符号，并按 mouse 物种重新解析基因。

### 歧义澄清

```text
刚才那篇讲了什么？
```

在上一轮存在多个候选且未选中单篇时，预期返回澄清请求。

## 验收记录

- 自动化 API 客户端测试：`tests/unit/test_streamlit_client.py`，7 项通过。
- Streamlit AppTest 页面冒烟：`tests/unit/test_streamlit_app.py`，3 项通过。
- 真实 Streamlit 服务启动探测：`/_stcore/health` 返回 200。
- 全量测试：`pytest`。
- 真实外部内容未在 T15 重跑；工具、引用和多轮行为由 T05-T13 自动化回归覆盖。

## T17 MVP 验收结果

- 案例 A 复杂单轮：通过，获取 5 篇文献和 `NM_000546.6`。
- 案例 B 摘要翻译：通过，复用 PMID `42196600`，工具调用数为 0。
- 案例 C 基因名错误：通过预期失败路径，返回 `NOT_FOUND`。
- 案例 D PubMed 超时：通过，重试后明确返回 `TIMEOUT`。
- 案例 E 物种切换：通过，切换为 mouse Trp53 并获取 `NM_011640.4`。

完整任务 ID、耗时、token、trace 和安全检查见 `docs/release-checklist.md`。
