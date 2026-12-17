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

也可只给文献来源，由工具从文章里解析基因：

```json
{
  "from_pmid": "42196600",
  "species": "mouse"
}
```

`gene_symbol` 与 `from_pmid` 必须二选一，同时给出或都不给都会被输入校验拒绝。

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

`from_pmid` 走另一条链路：先用 efetch 取题录与摘要，按大写符号形态提取候选基因名
（过滤 DNA / PCR 这类技术缩写），再用一次 ESearch 批量确认，按候选出现顺序取第一个官方
符号完全一致的记录；只回来一条记录时接受别名匹配。ELink 的 pubmed→gene 链接已不返回
linksetdbs，因此不再使用。

## search_literature

输入：

```json
{
  "query": "TP53 cancer",
  "date_from": "2026-09-01",
  "date_to": "2026-11-30",
  "max_results": 5,
  "retstart": 0,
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
- 翻页：`retstart`，仅在大于 0 时发送；「再来 N 篇」据此续取；
- 日期范围：`datetype=pdat`、`mindate`、`maxdate`，格式为 `YYYY/MM/DD`；
- 排序：`pub_date_desc -> pub date`、`relevance -> relevance`；
- 调用方标识：`tool`、`email`，以及可选 `api_key`。

检索式约束：`query` 必须是英文 PubMed 检索式。意图层负责把中文主题翻译成英文术语并
拼上 MeSH / 字段标签；若模型仍返回纯中文且带基因符号，意图层会退化为
`<gene>[Title/Abstract]` 并记录假设，避免零命中。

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
  "pmids": ["12345678"],
  "include_full_text": false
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
- publication_types（证据类型标签，已剔除 `Journal Article` 这类泛类型）
- pmcid、full_text_sections（仅在 `include_full_text=true` 且 PMC 有开放全文时出现）

### PubMed 详情实现约束

`PubMedDetailsTool.get_article_details()` 使用：

- `esummary.fcgi`：标题、期刊、发表日期、DOI 与证据类型；
- `efetch.fcgi`：摘要 XML；
- PMC ID Converter + `efetch.fcgi?db=pmc`：`include_full_text=true` 时的正文段落。

约束：

- 输入 PMID 必须全部为数字；
- 请求只包含调用方明确传入的 PMID；
- ESummary 中不存在的 PMID 不会进入结果；
- 返回顺序与输入 PMID 顺序一致；
- 摘要缺失时 `abstract` 为 `null`，且 `abstract_available=false`；
- `source_url` 固定为 `https://pubmed.ncbi.nlm.nih.gov/<PMID>/`；
- 全文只取章节标题与段落，最多 6 段、总计约 6000 字；任何一步失败都退回摘要级结果，不影响主流程。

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

发现 → 详情 → 下载三步都走 NCBI E-utilities，按 `sequence_type` 分支：

| sequence_type | 发现（esearch） | 详情/下载 db | accession 前缀 |
|---|---|---|---|
| `cdna` | `<gene_id>[gene] AND srcdb_refseq[prop] AND biomol_mrna[prop]` | `nuccore` | `NM_` |
| `genomic` | `<gene_id>[gene] AND srcdb_refseq[prop] AND biomol_genomic[prop]` | `nuccore` | `NG_` |
| `protein` | `<gene_id>[gene] AND srcdb_refseq[prop]` | `protein` | `NP_` |

`retmax=100`；详情取 `accessionversion` 与 `title`；下载用 `rettype=fasta`、`retmode=text`。只接受 `NG_` 基因区记录，不拉取整条染色体（`NC_`）。

> 早期实现用 `elink.fcgi` 的 `gene_nuccore_refseqrna` 链接来发现转录本。NCBI 已不再为 gene→nuccore 返回 `linksetdbs`（JSON 与 XML、`neighbor_history` 均为空，TP53 / BRCA1 / Trp53 三个基因、三种 linkname 全部为 0），因此改为用 ESearch 直接检索，其余步骤不变。

真实 spike（2026-12-17，真实接口）：

- `7157` human → cdna `NM_000546.6`（2512 bp）、genomic `NG_017013.2`（32772 bp）、protein `NP_001394193.1`（393 aa）；
- `22059` mouse → cdna `NM_011640.4`（1728 bp）、protein `NP_001120705.1`（381 aa）；小鼠无 RefSeq 基因区记录，genomic 返回 `NOT_FOUND` 并给出改用其他类型的建议。

错误映射：

- ESearch 明确返回空 `idlist` → `NOT_FOUND`，提示按类型排查并给出「可改用其他序列类型」建议；
- ESearch 结构缺失或 ID 非数字 → `UPSTREAM_UNAVAILABLE`（不误报成「基因没有转录本」）；
- genomic 只命中 `NC_` 染色体记录 → `NOT_FOUND`（不下载整条染色体）。

选择规则：

1. cdna：只看 `NM_`，优先标题含 `transcript variant 1`，多个时取基础 accession 数字最小者；无 variant 1 且多个候选返回 `AMBIGUOUS_ENTITY`；
2. genomic / protein：按 ESearch 相关性顺序取第一条 `NG_` / `NP_`（避免无明确版本号时反复澄清）；
3. 没有符合前缀的候选时返回 `NOT_FOUND`。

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
| `TaskState` | `session_id`、`task_id`、`user_intent`、`active_gene`、`species`、`pmids`、`selected_pmid`、`sequence_accession`、`artifacts`、`steps`、`evidence`、`pending_clarification`、`pending_slot`、`step_count`、`status` | `species=human`、`step_count=0`、`status=created`、`pending_slot` 仅取 `gene_symbol`/`pmid` |
| `PlanStep` | `step_id`、`tool_name`、`arguments`、`description`、`depends_on`、`status` | `status=pending` |
| `EvidenceRecord` | `step_id`、`tool_name`、`source`、`data`、`retrieved_at` | 持久化工具证据，供多轮追问复用 |
| `ToolError` | `code`、`message`、`retryable`、`suggestions` | `retryable` 由错误码自动推导 |
| `ToolResult[T]` | `ok`、`data`、`error`、`source`、`retrieved_at` | 成功结果不得带 error，失败结果必须带 error |
| `LiteratureArticle` | `pmid`、`title`、`journal`、`publication_date`、`doi`、`abstract`、`abstract_available`、`source_url` | PMID 必须为数字；缺少摘要时 `abstract_available=false` |
| `GeneRecord` | `gene_id`、`official_symbol`、`species`、`aliases`、`source_url` | `species=human` |
| `SequenceArtifact` | `accession`、`sequence_type`、`species`、`length`、`artifact_path`、`source_url`、`checksum`、`retrieved_at` | 不包含完整序列正文 |

所有领域模型均禁止未知字段，避免工具或 LLM 传入未声明数据。`TaskState.steps` 从 T11 起持久化计划步骤及其 pending/running/completed/failed/skipped 状态；`TaskState.evidence` 从 T12 起保存可复用的工具证据；`TaskState.pending_slot` 记录待澄清槽位，供下一轮直接填槽。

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
