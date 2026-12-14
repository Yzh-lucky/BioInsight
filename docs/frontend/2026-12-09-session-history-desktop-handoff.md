# 桌面工作台会话历史修改文档

> 生成日期：2026-12-09
> 适用范围：仅 `src/bioinsight/ui/desktop/`，不包含 Streamlit
> 后端状态：已完成并通过测试

## 1. 目标

在桌面工作台左侧显示历史会话。新建会话时保留旧会话；点击历史会话后恢复其消息、文献/序列卡片、证据检查器和任务状态，并允许在该会话继续追问。

本次不增加删除、重命名、搜索和跨用户隔离能力。

## 2. 已完成后端接口

### 2.1 获取会话列表

```http
GET /sessions
```

响应：

```json
{
  "sessions": [
    {
      "session_id": "abc123",
      "title": "查询人类 TP53 的最新文献",
      "preview": "TP53 结果已整理……",
      "created_at": "2026-12-09T10:00:00Z",
      "updated_at": "2026-12-09T10:05:00Z",
      "message_count": 4,
      "task_count": 2,
      "latest_task_id": "task-123",
      "latest_task_status": "completed"
    }
  ]
}
```

列表按 `updated_at` 倒序。没有历史时返回 `{"sessions": []}`。

### 2.2 获取会话详情

```http
GET /sessions/{session_id}
```

响应包含：

```json
{
  "session_id": "abc123",
  "title": "查询人类 TP53 的最新文献",
  "preview": "TP53 结果已整理……",
  "created_at": "2026-12-09T10:00:00Z",
  "updated_at": "2026-12-09T10:05:00Z",
  "messages": [
    {
      "message_id": 1,
      "role": "user",
      "content": "查询 TP53",
      "task_id": "task-123",
      "created_at": "2026-12-09T10:01:00Z"
    }
  ],
  "tasks": [
    {
      "session_id": "abc123",
      "task_id": "task-123",
      "status": "completed",
      "user_intent": "查询 TP53",
      "active_gene": "TP53",
      "species": "human",
      "pmids": ["12345678"],
      "selected_pmid": "12345678",
      "sequence_accession": "NM_000546.6",
      "artifacts": [],
      "steps": [],
      "evidence": [],
      "pending_clarification": null,
      "step_count": 2
    }
  ]
}
```

不存在会话时返回统一 `NOT_FOUND` 404 错误：

```json
{
  "error": {
    "code": "NOT_FOUND",
    "message": "session not found: abc123",
    "retryable": false,
    "details": {},
    "suggestions": []
  }
}
```

## 3. 需要修改的桌面文件

- `src/bioinsight/ui/desktop/index.html`
- `src/bioinsight/ui/desktop/app.js`
- `src/bioinsight/ui/desktop/styles.css`

不要修改 `src/bioinsight/ui/streamlit_app.py`。

## 4. 界面修改

### 4.1 左侧栏

在现有“当前会话”摘要下方新增“历史会话”区域：

```html
<div class="section-label history-label">
  <span>历史会话</span>
  <span id="historyCount">0</span>
</div>
<div class="session-history" id="sessionHistory" aria-live="polite"></div>
```

历史项使用现有 `session-row` 视觉基础，但改为可点击按钮：

- 标题；
- `updated_at` 格式化后的时间；
- 简短 preview 或状态；
- 当前会话高亮；
- 会话 ID 短码；
- hover、focus-visible、加载态和空态。

建议 DOM 结构：

```html
<button class="session-row history-row active" type="button" data-session-id="abc123">
  <span class="session-state"></span>
  <div class="session-copy">
    <div class="session-title">查询人类 TP53 的最新文献</div>
    <div class="session-meta">今天 10:05 · 2 轮</div>
  </div>
  <span class="session-shortcut">abc123</span>
</button>
```

空态文案：

```text
暂无更早会话
```

加载失败时显示重试按钮，不覆盖中心区当前内容。

### 4.2 当前会话区

保留现有“当前会话”卡片。切换历史会话后，需要同步更新：

- `sessionTitle`；
- `sessionMeta`；
- `sessionShort`；
- 中心区任务标题、任务 ID 和状态徽章；
- 证据检查器；
- 输入框可用状态。

## 5. JavaScript 修改

### 5.1 state 和 DOM

在 `state` 增加：

```javascript
sessions: [],
historyLoading: false,
historyError: null,
```

在 `els` 增加：

```javascript
historyList: document.getElementById('sessionHistory'),
historyCount: document.getElementById('historyCount'),
```

### 5.2 启动流程

将 `init()` 中“直接创建新会话”的逻辑改为：

```text
加载 GET /sessions
  -> 有会话：打开第一个最近会话
  -> 无会话：POST /sessions 创建
  -> 详情加载失败：显示可重试错误，不伪造历史内容
```

建议新增函数：

- `loadSessions()`
- `renderSessionHistory()`
- `openSession(sessionId, { quiet })`
- `historyMessagesFromDetail(detail)`
- `historyPayloadFromTask(task, assistantMessage)`
- `syncSessionFromHistory(detail)`

### 5.3 新建会话

保留现有 `POST /sessions` 调用，但不要在创建前清空历史数组。创建成功后：

1. 设置新会话为当前会话；
2. 清空中心区为欢迎态；
3. 刷新 `GET /sessions`；
4. 重新渲染历史列表，旧的会话项必须保留；
5. 焦点回到输入框。

现有 `Ctrl/Cmd + N`、菜单和按钮都应复用同一个 `createSession()` 流程。

### 5.4 切换会话

点击历史项时：

```javascript
const response = await requestJSON(`/sessions/${encodeURIComponent(sessionId)}`);
```

然后：

- 用 `response.messages` 构造现有 `state.messages`；
- 用 `response.tasks` 按 `task_id` 匹配助手消息；
- 把最近任务放入 `state.taskState`；
- 设置 `state.latestPayload`；
- 清空 `state.trace`，只保留“加载 / 刷新 Trace”入口；
- 重新调用现有 `renderMessages()`、`renderInspector()`、`renderTraceEmpty()`、`updateContextAndStatus()`。

助手消息的历史 payload 建议为：

```javascript
{
  task_id: task.task_id,
  status: task.status,
  answer: assistantMessage.content,
  answer_status: task.status === 'failed'
    ? 'failed'
    : (task.evidence?.length || task.artifacts?.length ? 'complete' : 'no_evidence'),
  citations: [],
  evidence: task.evidence || [],
  artifacts: task.artifacts || [],
  errors: [],
  clarification_needed: task.pending_clarification || null,
}
```

`task.evidence` 的结构与现有 `flattenEvidence()` 兼容，因此文献卡片可以复用现有渲染逻辑；序列卡片继续使用 `task.artifacts` 和现有 `downloadArtifact()`。

历史详情当前不存储回答 compose 时的 citation key 列表，因此历史页允许不显示可点击引用链接，但必须保留回答正文和 evidence/artifact 卡片。不要为了补充历史引用而修改现有回答生成流程。

### 5.5 发送消息后刷新列表

每轮消息成功后刷新会话列表：

- 更新当前会话标题；
- 更新 `updated_at`；
- 按最近更新时间调整列表顺序；
- 更新消息数和任务数；
- 不重新创建当前会话。

## 6. CSS 修改

在现有左栏样式中增加：

- `.history-label`：历史区域标题；
- `.session-history`：历史列表容器；
- `.history-row`：可点击历史项；
- `.history-row.active`：当前会话；
- `.history-empty` / `.history-error`：空态和失败态；
- `.history-loading`：加载态；
- 窄屏下的标题截断和换行规则；
- `:focus-visible` 键盘焦点样式。

历史列表应限制高度并在左栏内部滚动，不能挤压底部提示和输入区。

## 7. 兼容性要求

- 不修改现有 `POST /sessions`、消息、任务、Trace、artifact 接口；
- 不改变单轮、多轮、引用校验和工具失败处理；
- 不修改 Streamlit；
- 不删除现有本地会话数据；
- 不把 API Key、数据库路径或内部堆栈放入前端；
- 历史恢复失败时保留当前会话，不切换到半加载状态；
- 所有动态文本使用现有 `escapeHtml()`。

## 8. 验收标准

- 新建两个会话后，旧会话仍显示在历史列表；
- 刷新页面后，最近会话默认打开，其他会话仍可切换；
- 点击历史项后，中心区显示该会话的历史消息；
- 文献卡片、序列卡片、证据检查器和任务状态能够恢复；
- 在旧会话继续发送消息后，列表顺序和消息数更新；
- 不存在的会话不会破坏当前页面；
- 现有桌面工作台测试、单轮/多轮测试、Trace 和下载测试不回归；
- `pytest`、`ruff` 和 `mypy` 通过。