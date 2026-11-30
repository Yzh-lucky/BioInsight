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
  ui/               Streamlit 演示界面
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
  pending_clarification
  step_count
  status
```

## 4. 执行流程

```text
Session
  -> Intent Parser
  -> Entity Resolver
  -> Planner
  -> Step Executor
  -> Tool Validator
  -> Evidence Store
  -> Answer Composer
```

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