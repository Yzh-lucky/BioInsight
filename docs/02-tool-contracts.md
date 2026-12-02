# Tool Contracts

所有工具共享返回结构：

```json
{
  "ok": true,
  "data": {},
  "error": null,
  "source": "PubMed",
  "retrieved_at": "2026-11-30T00:00:00+08:00"
}
```

错误结构：

```json
{
  "ok": false,
  "data": null,
  "error": {
    "code": "NOT_FOUND",
    "message": "No matching gene was found",
    "retryable": false,
    "suggestions": []
  },
  "source": "NCBI",
  "retrieved_at": "2026-11-30T00:00:00+08:00"
}
```

## resolve_gene

输入：

```json
{
  "gene_symbol": "TP53",
  "species": "human"
}
```

输出：

```json
{
  "gene_id": "7157",
  "official_symbol": "TP53",
  "species": "human",
  "aliases": ["P53", "TRP53"],
  "source_url": "https://..."
}
```

### NCBI Gene 实现约束

`NCBIGeneTool.resolve_gene()` 使用 Gene 数据库：

- `esearch.fcgi`：按基因符号和物种检索 Gene ID；
- `esummary.fcgi`：获取官方符号、别名和描述信息。

物种映射：

```text
human -> Homo sapiens
mouse -> Mus musculus
```

约束：

- Gene ID 必须来自 NCBI ESearch，不能由模型生成；
- 无结果返回 `NOT_FOUND`；
- 多个候选返回 `AMBIGUOUS_ENTITY`，候选 `Gene ID: official_symbol` 列表放入 `suggestions`；
- 成功结果返回官方符号、Gene ID、用户请求的规范物种名、别名和 NCBI Gene 来源 URL。

## search_literature

输入：

```json
{
  "query": "TP53 cancer",
  "date_from": "2026-09-01",
  "date_to": "2026-11-30",
  "max_results": 5,
  "sort": "pub_date_desc"
}
```

输出：

```json
{
  "pmids": ["12345678"],
  "count": 1
}
```

### PubMed ESearch 实现约束

`PubMedSearchTool.search_literature()` 调用：

```text
https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi
```

请求参数：

- 固定：`db=pubmed`、`retmode=json`；
- 查询：`term`；
- 限制：`retmax`；
- 日期范围：`datetype=pdat`、`mindate`、`maxdate`，格式为 `YYYY/MM/DD`；
- 排序：`pub_date_desc -> pub date`、`relevance -> relevance`；
- 调用方标识：`tool`、`email`，以及可选 `api_key`。

返回约束：

- `pmids` 只能包含来自 PubMed 响应的纯数字 PMID；
- `count` 使用 PubMed ESearch 返回的总命中数；
- 空结果返回成功结果，`pmids=[]`、`count=0`；
- HTTP 429 返回 `RATE_LIMITED`；
- 超时返回 `TIMEOUT`；
- 5xx 或无效上游响应返回 `UPSTREAM_UNAVAILABLE`；
- 4xx 参数错误返回 `INVALID_ARGUMENT`。

## get_article_details

输入：

```json
{
  "pmids": ["12345678"]
}
```

输出包含：

- PMID
- title
- journal
- publication_date
- doi
- abstract
- abstract_available
- source_url

### PubMed 详情实现约束

`PubMedDetailsTool.get_article_details()` 使用：

- `esummary.fcgi`：标题、期刊、发表日期和 DOI；
- `efetch.fcgi`：摘要 XML。

约束：

- 输入 PMID 必须全部为数字；
- 请求只包含调用方明确传入的 PMID；
- ESummary 中不存在的 PMID 不会进入结果；
- 返回顺序与输入 PMID 顺序一致；
- 摘要缺失时 `abstract` 为 `null`，且 `abstract_available=false`；
- `source_url` 固定为 `https://pubmed.ncbi.nlm.nih.gov/<PMID>/`。

## get_sequence

输入：

```json
{
  "gene_id": "7157",
  "species": "human",
  "sequence_type": "cdna",
  "format": "fasta"
}
```

输出：

- accession
- sequence_type
- length
- artifact_path
- source_url
- checksum

完整序列不直接返回给模型。

### NCBI 序列实现约束

真实 spike（2026-11-30）：

- Gene ID `7157` → ELink 返回 26 个 RefSeq RNA 链接；
- 最终选择 `NM_000546.6`（TP53 transcript variant 1）；
- 真实 FASTA 序列长度为 `2512`；
- FASTA SHA-256 为 `sha256:b29a603f664c8853c80d7550de1db1cf859f9d987a78c0fd81029543ac3fb318`。

转录本选择规则：

1. 只考虑 `NM_` 开头的 curated RefSeq mRNA；
2. 优先标题包含 `transcript variant 1` 的转录本；
3. 多个 variant 1 时，选择基础 accession 数字最小者作为确定性 tie-break；
4. 没有 variant 1 且存在多个 `NM_` 时返回 `AMBIGUOUS_ENTITY` 和候选列表；
5. 没有 `NM_` 转录本时返回 `NOT_FOUND`。

FASTA 写入 `ARTIFACT_DIR/sequences/<accession>.fasta`，工具结果只返回 accession、长度、artifact 路径、来源 URL、checksum 和检索时间，不返回完整序列正文。

## 统一错误码

```text
TIMEOUT
RATE_LIMITED
UPSTREAM_UNAVAILABLE
INVALID_ARGUMENT
INVALID_MODEL_OUTPUT
NOT_FOUND
AMBIGUOUS_ENTITY
PERMISSION_DENIED
MAX_STEPS_EXCEEDED
INTERNAL_ERROR
```

## Pydantic 共享模型

T02 起，以下结构由 `bioinsight.domain.models` 统一定义，业务模块不得重复声明：

| 模型 | 关键字段 | 默认/约束 |
|---|---|---|
| `TaskState` | `session_id`、`task_id`、`user_intent`、`active_gene`、`species`、`pmids`、`selected_pmid`、`sequence_accession`、`artifacts`、`steps`、`evidence`、`pending_clarification`、`step_count`、`status` | `species=human`、`step_count=0`、`status=created` |
| `PlanStep` | `step_id`、`tool_name`、`arguments`、`description`、`depends_on`、`status` | `status=pending` |
| `EvidenceRecord` | `step_id`、`tool_name`、`source`、`data`、`retrieved_at` | 持久化工具证据，供多轮追问复用 |
| `ToolError` | `code`、`message`、`retryable`、`suggestions` | `retryable` 由错误码自动推导 |
| `ToolResult[T]` | `ok`、`data`、`error`、`source`、`retrieved_at` | 成功结果不得带 error，失败结果必须带 error |
| `LiteratureArticle` | `pmid`、`title`、`journal`、`publication_date`、`doi`、`abstract`、`abstract_available`、`source_url` | PMID 必须为数字；缺少摘要时 `abstract_available=false` |
| `GeneRecord` | `gene_id`、`official_symbol`、`species`、`aliases`、`source_url` | `species=human` |
| `SequenceArtifact` | `accession`、`sequence_type`、`species`、`length`、`artifact_path`、`source_url`、`checksum`、`retrieved_at` | 不包含完整序列正文 |

所有领域模型均禁止未知字段，避免工具或 LLM 传入未声明数据。`TaskState.steps` 从 T11 起持久化计划步骤及其 pending/running/completed/failed/skipped 状态；`TaskState.evidence` 从 T12 起保存可复用的工具证据。

## 状态枚举

```text
TaskStatus: created | running | waiting_for_clarification | completed | failed | cancelled
StepStatus: pending | running | completed | failed | skipped
SequenceType: cdna | genomic | protein
```

## 工具基础协议

`bioinsight.tools.base` 提供：

- `ToolContext`：`trace_id`、可选 `session_id`/`task_id`、`step`；
- `BaseTool[InputT, OutputT]`：包含 `name`、`description`、`input_model` 和异步 `run()`；
- `ToolResult[T]`：从领域模型重导出，工具实现统一返回该结构。

`SequenceArtifact` 只保存序列元数据和 artifact 路径。完整 FASTA/序列正文不得进入 `TaskState`、`ToolResult.data` 或 LLM 上下文。

## 工具执行器

`ToolRegistry`：

- 将工具名映射到输入 Schema 和工具实例；
- 重名注册直接失败；
- 未注册工具由执行器转换为 `INVALID_ARGUMENT`。

`ToolExecutor`：

- 调用前先拒绝未知字段并执行 Pydantic 参数校验；
- 最大重试次数来自 `TOOL_MAX_RETRIES`；
- 仅重试 `retryable=true` 的统一错误，使用指数退避；
- 工具抛出的所有异常转换为 `ToolResult`，未知异常使用 `INTERNAL_ERROR`；
- 每次调用记录工具名、输入摘要、输出摘要、状态、延迟、错误码和重试次数；
- 存在 `task_id` 时写入 `tool_calls`，并通过结构化日志关联 trace/session/task。
