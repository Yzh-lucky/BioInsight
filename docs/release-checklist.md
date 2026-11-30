# BioInsight MVP 发布清单

## 发布信息

- 版本：`0.1.0`
- 验收日期：2026-11-30
- 发布范围：FastAPI + Streamlit + SQLite 的单机 MVP
- 验收依据：`docs/00-mvp.md` 案例 A-E
- 详细评测：`docs/evaluation-report.md`

## 验收结果总览

| 案例 | 验收结果 | 任务 ID | 端到端耗时 | Token | 关键证据 |
|---|---|---|---:|---:|---|
| A 复杂单轮任务 | 通过 | `task-bb311424b08d4a63b7dd35486fc13c9c` | 约 32.1 s | 15,978 | 5 个 PMID；`NM_000546.6`，2,512 bp |
| B 摘要翻译 | 通过 | `task-084ce0ef63dd4ea3b9d079804bf78f53` | 6.9 s | 4,488 | 复用 PMID `42196600`，工具调用数 0 |
| C 基因名错误 | 通过（预期失败路径） | `task-356c97ae3df344ddb6aefb1a467c5731` | 5.6 s | 2,524 | 返回 `NOT_FOUND`，详情工具未执行 |
| D 工具失败 | 通过（确定性注入） | `task-d` | 2.4 ms（本地） | 0 | 3 次尝试后返回 `TIMEOUT`，retry_count=2 |
| E 物种切换 | 通过 | `task-7d5db00d6fe841ac82f5c5e6f3f18a78` | 32.9 s | 15,162 | 人 TP53 → 小鼠 Trp53；`NM_011640.4`，1,728 bp |

## 案例 A：复杂单轮

输入：

```text
帮我查一下人类 TP53 的最新文献，并获取标准转录本序列。
```

实际结果：

- 检索到 5 个 PMID，并成功获取文献标题、摘要、DOI 与检索时间。
- NCBI Gene 解析出 human TP53，Gene ID `7157`。
- 获取 canonical cDNA `NM_000546.6`，长度 `2,512 bp`。
- 工具链：
  1. `search_literature`：成功
  2. `get_article_details`：成功
  3. `resolve_gene`：成功
  4. `get_sequence`：成功
- 最终回答通过引用校验，包含真实 PMID、DOI、accession、来源与检索时间。
- 首次回答生成曾因出现非 evidence ID 被拒绝，重新生成后通过；引用门禁按预期生效。

## 案例 B：摘要翻译

输入：

```text
把第一篇文献的摘要翻译成中文。
```

实际结果：

- 复用上一轮 `selected_pmid=42196600`。
- 未调用 PubMed 或任何其他工具。
- 翻译内容来自已保存摘要，并保留 PMID、DOI、来源与检索时间。
- 未重新检索，也未错误复用其他文献。

## 案例 C：基因名错误

输入：

```text
查一下 TP5X 的文献。
```

实际结果：

- PubMed 检索返回空结果。
- 运行时识别上游空结果并返回 `NOT_FOUND`。
- 不再使用空 PMID 列表调用详情工具。
- 回答明确说明没有可用证据，没有虚构 PMID、DOI 或 accession。

## 案例 D：工具失败

场景：PubMed 请求连续超时。

实际结果：

- 通过 `httpx.MockTransport` 注入 `ReadTimeout`，不依赖真实网络。
- 共尝试 3 次（首次 + 2 次重试）。
- 最终错误码：`TIMEOUT`。
- trace 记录 `retry_count=2`。
- 回答生成明确报告失败，不包装成成功。

## 案例 E：物种切换

输入：

```text
换成小鼠的同源基因再查一下。
```

实际结果：

- 从上一轮状态保留基因符号 `TP53`。
- 重新执行 NCBI Gene 解析，得到 mouse `Trp53`，Gene ID `22059`。
- 获取小鼠 cDNA `NM_011640.4`，长度 `1,728 bp`。
- 人类序列 `NM_000546.6` 仍保留在历史 artifact 中。
- 工具链：
  1. `search_literature`：成功
  2. `get_article_details`：成功
  3. `resolve_gene`：成功
  4. `get_sequence`：成功

## 引用完整性检查

- 回答生成器只接受已持久化 evidence 和 artifact 元数据。
- PMID、DOI、accession 必须存在于 evidence 中，否则返回 `INVALID_MODEL_OUTPUT`。
- 评测脚本 `scripts/evaluate.py` 验证 13 个已执行案例中的引用 ID。
- 多轮集成测试验证任务 PMID 只来自工具实际返回结果。

## 安全与隐私检查

- [x] `.env` 未被 Git 跟踪。
- [x] `.env.example` 仅包含空占位符和默认配置。
- [x] 日志不输出 API Key、完整提示词或模型输出正文。
- [x] Streamlit 前端只读取 `BIOINSIGHT_API_URL`，不读取后端凭据。
- [x] 仓库中没有提交日志文件、`.streamlit/secrets.toml` 或截图。
- [x] API 错误结构不包含服务端凭据。
- [x] 密钥扫描仅发现空占位符和测试 fixture，不含真实密钥。

## 自动化检查

```powershell
.\.venv\Scripts\python.exe -m pytest -v
.\.venv\Scripts\python.exe -m ruff check src tests scripts
.\.venv\Scripts\python.exe -m mypy src scripts
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe scripts/evaluate.py --output docs/evaluation-report.md
```

结果：

- pytest：151 passed
- Ruff：通过
- mypy：40 个源文件通过
- pip check：无依赖冲突
- Streamlit 启动探测：`/_stcore/health` 返回 200
- 离线评测：13/13 已执行案例通过，2 个未覆盖案例明确跳过

## 已知限制

- 案例 A 的最终回答生成具有一次重试，说明模型仍可能偶发输出非 evidence ID；引用门禁会拒绝，但会增加延迟和 token。
- 离线评测延迟是本地 deterministic harness 延迟，不代表外部 API 延迟。
- 文档评测案例 14、15 尚未实现自动判定，报告中明确标记为 skipped。
- MVP 使用单进程 SQLite 和单应用数据库会话，适合本地演示，不作为高并发生产配置。

## 发布结论

MVP 满足案例 A-E 的演示与验收要求，可以进入交付演示阶段。