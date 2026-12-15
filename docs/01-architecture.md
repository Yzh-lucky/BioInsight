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
  step_count
  status
```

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


## 5. 异常分层

| 错误类型 | 处理者 | 策略 |
|---|---|---|
| 超时 | 执行器 | 指数退避，最多 2 次 |
| 429 | 执行器 | 退避后重试 |
| 5xx | 执行器 | 退避后重试 |
| 参数非法 | 规划器 | 校验错误反馈给模型 |
| 基因不存在 | 实体解析 | 给出候选或澄清 |
| 结果为空 | 规划器 | 有限次改写查询 |
| 模型输出非法 | LLM 网关 | 结构化修复重试 |
| 达到步数上限 | 执行器 | 停止并报告 |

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
