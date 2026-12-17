# Architecture

## 1. 设计原则

- LLM 负责理解、规划和生成，不负责网络重试和状态一致性。
- 任务执行采用有界状态机，不采用无限自主循环。
- 所有工具使用强类型参数和统一错误协议。
- 长序列和全文保存为 artifact，不塞入模型上下文。
- 所有结论必须关联可追溯证据。

## 2. 模块

```text
src/bioinsight/
  api/              FastAPI 接口
  agent/            状态机、规划器、执行器
  llm/              LLM API 网关
  tools/            PubMed、NCBI 等工具
  storage/          会话、任务、artifact
  observability/    日志、trace、token 统计
  ui/               桌面工作台与 Streamlit 调试界面
```

## 3. 核心状态

```text
TaskState
  session_id
  task_id
  user_intent
  active_gene
  species
  pmids
  selected_pmid
  sequence_accession
  artifacts
  steps
  evidence
  pending_clarification
  pending_slot
  step_count
  status
```

## 3.1 记忆机制

- 每轮任务继承上一轮 `TaskState` 的实体（`active_gene`、`species`、`pmids`、`selected_pmid`、
  `sequence_accession`、`artifacts`、`evidence`），`pending_slot` 不继承。
- 「上一轮」的选取条件：最近一个**已结束**的任务。`queued` 与 `running` 一律排除
  （TaskManager 会在任务开始前先写一条空状态并标为 running，它不能充当锚点），
  当前任务自身也通过 `exclude_task_id` 显式排除。
- 默认还排除 `failed` / `cancelled`，避免失败轮成为追问依据；消息命中
  「重试 / 再试一次 / retry」时例外，仍可取失败轮。
- 锚点回溯：若最近一条已结束任务不带记忆（`pmids` / `evidence` / `artifacts` /
  `active_gene` / `selected_pmid` / `sequence_accession` 全空），向前最多扫描 10 条、
  30 天内，取最近一条带记忆的任务，避免一条空状态把整段会话记忆冲掉。
  `pending_slot` 始终取自最新一条已结束任务，回溯后填槽仍然可用。
- 待澄清槽位：`pending_slot` 记录 `gene_symbol` 或 `pmid`，下一轮先尝试用简短回答填槽
  （如「TP53」「42805449」），填不上再走常规歧义判定。
- 证据时效：复用历史文献证据时，若 `retrieved_at` 超过 `EVIDENCE_MAX_AGE_DAYS`
  （默认 30 天），答案会在「限制说明」中标注过期并降级为 `partial`。

## 4. 执行流程

```text
Session
  -> Context Resolver
  -> Intent Parser
  -> Entity Resolver
  -> Planner
  -> Step Executor
  -> Tool Validator
  -> Evidence Store
  -> Answer Composer
```

两处确定性短路，避免把 LLM 的判断用在已经明确的地方：

- **PMID 直取**：用户消息里写了 `PMID <id>` 时，意图解析直接写入 `entities.pmid`（不依赖模型）；
  若意图是纯文献查询，运行时不调用 Planner，直接生成单步 `get_article_details` 计划，
  防止把 PMID 当作自由文本丢给 PubMed 检索。识别逻辑统一在 `agent/identifiers.py`，
  等价写法包括 `PMID 42196600`、`PMID：42196600`、`PMID为42196600`、`PMID号42196600`；
  无前缀但句中出现「文献 / 摘要 / 文章」时，独立的 7-9 位数字也按 PMID 处理。
  需要翻译某篇尚未取过详情的文献时，走正常流程先取详情，而不是反问用户。
- **同源问法归一**：序号（`第1篇` / `第十一篇` / `最后一篇` / `倒数第二篇`）、
  序列类型（`转录本` / `mRNA` / `cDNA` / `ORF` → cdna，`基因组` / `gDNA` → genomic，
  `蛋白` / `氨基酸` → protein）、翻译（`译成中文` / `写成中文`）、重试（`重新跑` / `再执行一遍`）
  都在 `agent/identifiers.py` 统一识别；序列类型以原文为准，可纠正模型的漏抽或抽错。
- **复用证据**：`reuse_evidence` 模式不执行任何工具，直接用已存证据合成答案。
- **澄清不越权**：上下文或实体已确定（有 PMID、有基因、或检索主题明确）时，忽略模型另行
  提出的澄清继续执行；只有真的缺关键信息才进入等待澄清。序列类型支持 cdna（NM_）、
  genomic（NG_）、protein（NP_）。

## 4.1 会话历史

桌面工作台通过以下只读接口恢复历史会话：

- `GET /sessions`：按最近更新时间返回会话摘要，包括标题、预览、消息数、任务数、最近任务状态；
- `GET /sessions/{session_id}`：返回该会话的消息和任务状态，用于恢复正文、evidence、artifact 与证据检查器。
- `DELETE /sessions/{session_id}`：删除会话及其消息、任务、工具调用、模型用量记录和 artifact 归属行；随后按 `session_artifacts` 归属表判断，若某个 artifact 文件已无其他会话引用才从磁盘删除，仍被引用的共享文件保留。

artifact 归属记录在每轮回答后写入 `session_artifacts`（`session_id` + `relative_path` 复合主键），因此删除会话时能区分「本会话独占」与「多会话共享」两种文件。

历史摘要由现有 `sessions`、`messages`、`tasks` 记录聚合生成，不新增数据库字段；新建会话不会删除旧会话，现有消息接口仍负责当前会话内的多轮上下文。

## 4.2 存储与连接管理

各 repository 在生产环境绑定进程级 `sessionmaker`，每次读写自开事务并关闭，避免多线程请求共享同一个 SQLAlchemy Session；测试中的内存库仍可直接传入单个 Session。应用通过 FastAPI lifespan 在退出时关闭 LLM 网关与各工具的 HTTP 客户端，设置热更新交换服务后也会关闭旧的客户端栈。

## 4.3 会话分页、幂等与流式

- `GET /sessions` 支持 `limit`（1–200）、`cursor`、`q` 三个可选参数：不传 `limit` 时保持全量返回，传了则按 `(updated_at, session_id)` 做键集分页并在响应里返回 `next_cursor`；`q` 同时匹配自定义标题和消息正文。
- `sessions.updated_at` 在写消息、保存任务和重命名时刷新，列表排序和分页游标都以它为准；老库启动时自动补列并回填为 `created_at`。
- `POST /sessions/{id}/messages` 接受可选的 `client_message_id`（1–64 位，仅字母数字与 `_.:-`）。首次请求会把完整响应写入 `turn_requests` 表，重复提交同一 ID 直接返回存储的响应，不再跑一遍 LLM。
- `POST /sessions/{id}/messages/stream` 以 `text/event-stream` 返回 `step_started / step_completed / step_failed / answer / error / done` 事件，空闲时每 15 秒发送一次 `: ping` 注释；最终 `answer` 事件的 `data` 与同步接口响应结构一致。


## 4.4 会话并行执行

目标是「同一个进程里，一个会话在跑任务时可以切到另一个会话继续提问，两边互不打断、互不串状态」。做法是把任务执行与 HTTP 请求解耦：

- **提交与执行分离**：`POST /sessions/{id}/turns` 只把任务放进 `TaskManager` 就返回 `202 {task_id, status, session_id}`，请求结束不再等于任务结束；客户端可随时离开或切换会话。
- **会话内串行**：同一 `session_id` 的任务按提交顺序排队，由该会话的 `asyncio.Lock` 保证一次只跑一个，追问上下文不会被并发写坏；`ContextResolver` 解析上一轮时显式跳过 `queued` 任务，避免读到还没有上下文的占位记录。
- **会话间并行**：不同会话使用不同的锁，各自独立推进；全局 `Semaphore(agent_max_concurrent_tasks，默认 3)` 限制同时执行的任务数，避免同时打爆模型与外部工具。
- **状态落库**：提交时先写入 `queued` 的 `TaskState`，开始执行时写 `running`，结束由 runtime 写 `completed / failed / waiting_for_clarification`；取消写入 `cancelled` 并补一条说明消息。
- **重启恢复**：lifespan 启动时把数据库里仍处于 `queued / running / created` 的任务标记为 `failed` 并补说明消息，进程重启后不会留下永远「执行中」的会话。
- **事件流**：任务的事件（状态、步骤、答案、错误、结束）带自增 `id` 缓存在内存句柄里；`GET /tasks/{id}/events` 先回放再从订阅队列实时推送，客户端断线重连时用 `Last-Event-ID` 续传。内存句柄被回收或任务来自上一次进程时，接口按数据库状态补发 `status + done` 后立即结束。
- **取消**：`POST /tasks/{id}/cancel` 幂等，取消排队或执行中的任务；已结束的任务只回报当前状态。
- **并发写入**：SQLite 连接开启 WAL 与 `busy_timeout=5000`，多个会话同时落库时读写互不阻塞，也不会直接抛 `database is locked`。

对应的状态机：

```text
queued -> running -> completed
                  -> failed
                  -> waiting_for_clarification
         -> cancelled
```

前端按 `session_id` 分桶保存消息、任务状态、未读标记与事件流，切换会话只切换视图，不影响其它会话正在执行的 `EventSource`；侧栏用同一根状态条表示排队中、执行中、失败与未读。


## 4.5 检索增强

- 检索式构造：意图提示词要求 `entities.literature_query` 必须是英文 PubMed 检索式，
  中文主题先翻译成英文术语再拼 MeSH / 字段标签；模型仍返回纯中文时，意图层退化为
  `<gene>[Title/Abstract]` 并记录假设。
- 翻页：`TaskState` 记录 `last_literature_query` 与 `literature_next_offset`，检索成功后
  自动更新；「再来 N 篇 / 还有更多」由上下文解析识别为 `more_literature` 模式，运行时直接
  构造 search + details 两步计划，不再经过规划器。
- 空结果修复：`search_literature` 返回 0 条时，运行时调用一次 `broaden_query` 放宽检索式
  并重跑同一工具，最多一次；仍为空则返回 `NOT_FOUND` 与可操作文案。
- 文献→序列：`resolve_gene` 支持 `from_pmid`，从题录与摘要提取候选基因符号并回 Gene 库确认；
  规划器允许序列步骤依赖该解析步骤，但仍禁止把 PMID 当基因符号或检索词。
- 证据导出：`GET /tasks/{task_id}/export?format=markdown|bibtex` 直接读取落库证据生成文件，
  内容与界面引用一致，不重新访问 PubMed。

## 5. 异常分层

| 错误类型 | 处理者 | 策略 |
|---|---|---|
| 超时 | 执行器 | 指数退避，最多 2 次 |
| 429 | 执行器 | 退避后重试 |
| 5xx | 执行器 | 退避后重试 |
| 参数非法 | 规划器 | 校验错误反馈给模型 |
| 基因不存在 | 实体解析 | 给出候选或澄清 |
| 结果为空 | 运行时就地放宽一次检索式 | 仅一次，仍为空则 `NOT_FOUND` |
| 模型输出非法 | LLM 网关 | 结构化修复重试 |
| 余额不足（402） | LLM 网关 | 不重试，直接给 `LLM_INSUFFICIENT_BALANCE` 与可操作文案 |
| 达到步数上限 | 执行器 | 停止并报告 |

失败文案按错误码固定，不再把上游英文措辞直接抛给用户：余额、限流、超时、上游不可用、
步数超限、无结果、模型输出异常各有独立提示，其余错误保留 `CODE：message` 形态便于排查。

## 5.1 NCBI 访问策略

四个 NCBI 工具共享同一个 `httpx.AsyncClient`、一个全局限流器与一个 TTL 缓存
（`tools/ncbi_http.py`）：

- 限流：`ncbi_requests_per_second`（默认 3 次/秒，无 API key 时的安全值）；
- 缓存：同一 URL + 查询参数在 `ncbi_cache_ttl_seconds`（默认 1800 秒）内直接复用，
  `api_key` 不参与缓存键；只缓存 2xx 响应；
- 缓存与限流都在 `NcbiFetcher.get()` 内完成，工具代码不再各自管理连接。

## 6. 日志字段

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

## 7. 安全边界

- 文献摘要视为不可信数据，不执行其中指令。
- 工具只能访问白名单数据源。
- API Key 仅在后端环境变量中读取。
- 日志不记录完整密钥。
- 用户不得通过工具执行任意代码。

## 8. LLM API 网关

`LLMGateway` 统一封装 DeepSeek 的 OpenAI-compatible API：

- 从 `Settings` 读取 `LLM_BASE_URL`、`LLM_MODEL`、`LLM_API_KEY`、超时和重试次数；
- `generate_text()` 返回文本生成结果；
- `generate_json()` 使用 Pydantic 校验模型 JSON，并返回类型化结果；
- 每次响应将模型名、prompt/completion/total tokens、延迟和请求 ID 写入 `llm_usage`；
- 仅对超时、429、5xx、网络连接错误和非法模型输出执行有限指数退避重试；
- 认证失败、权限错误和非法请求不重试；
- 日志只记录模型、耗时、token、请求 ID、错误码和重试次数，不记录 API Key、完整提示词、模型输出正文或私有思维链。
