# 桌面工作台会话删除功能修改文档

> 生成日期：2026-12-09
> 适用范围：仅 `src/bioinsight/ui/desktop/`
> 后端状态：已完成 `DELETE /sessions/{session_id}` 并通过测试

## 1. 需求目标

在桌面工作台左侧历史会话列表中，为每个会话项右侧增加三点“更多操作”图标。点击图标打开菜单，菜单中提供“删除”入口。用户确认后删除对应会话；删除当前会话时，自动切换到剩余最近会话；如果没有剩余会话，创建新的空白会话。

## 2. 后端接口

```http
DELETE /sessions/{session_id}
```

- 成功：HTTP `204 No Content`，无响应体。
- 会话不存在：HTTP `404`，统一错误结构 `NOT_FOUND`。
- 级联清理：
  - 该会话的消息；
  - 该会话的任务状态；
  - 关联的工具调用；
  - 关联的模型 token 用量记录。
- 不删除 artifact 文件，避免误删可能被其他会话复用的 FASTA 文件。

## 3. 涉及文件

- `src/bioinsight/ui/desktop/index.html`
- `src/bioinsight/ui/desktop/app.js`
- `src/bioinsight/ui/desktop/styles.css`

不要修改 Streamlit。

## 4. 历史会话项结构

当前历史项可能是单个 `<button>`。为了在右侧增加第二个操作按钮，历史项必须改为容器，内部包含“打开会话”和“更多操作”两个独立控件。不要在一个 `<button>` 内嵌套另一个 `<button>`。

建议结构：

```html
<div class="session-row history-row active">
  <button class="history-open" type="button" data-session-id="abc123" aria-current="page">
    <span class="session-state"></span>
    <span class="session-copy">
      <span class="session-title">查询 TP53</span>
      <span class="session-meta">今天 10:05 · 4 条消息 · 已完成</span>
    </span>
  </button>

  <details class="history-more">
    <summary aria-label="更多操作" title="更多操作">
      <svg class="icon"><use href="#i-more"></use></svg>
    </summary>
    <div class="history-menu-popover">
      <button class="history-delete" type="button" data-delete-session-id="abc123">
        删除
      </button>
    </div>
  </details>
</div>
```

规则：

- 只有 `.history-open` 绑定 `data-session-id`，点击它才切换会话。
- 点击三点按钮不得切换会话。
- 当前会话仍高亮。
- 三点按钮始终位于历史项右侧，不挤占标题和元信息。
- `summary` 使用现有 `#i-more` SVG symbol。

## 5. 删除流程

删除确认使用桌面工作台内的居中模态框，不使用浏览器原生 `window.confirm`。

1. 点击历史项“删除”后，打开居中模态框并显示目标会话标题与不可撤销提示。
2. 模态框提供“取消”和“删除会话”两个按钮。
3. 用户取消、点击遮罩或按 `Escape` 时不发送请求。
4. 用户点击“删除会话”后关闭模态框并发送 `DELETE /sessions/{session_id}`。
5. 删除期间：
   - 关闭当前历史菜单；
   - 设置 `state.historyLoading = true`；
   - 重新渲染历史列表，防止重复操作；
   - 显示轻量加载反馈。
6. 成功后：
   - 重新加载 `GET /sessions`；
   - 如果删除的是当前会话：剩余会话存在时打开最近会话，否则创建新的空白会话；
   - 如果删除的是其他会话：保持当前会话不变；
   - 显示 toast：`会话已删除`。
7. 失败时保留当前会话与历史列表，显示错误并恢复操作按钮。

### 5.1 模态框结构

```html
<div class="delete-confirm-modal" id="deleteConfirmModal" hidden>
  <section class="delete-confirm-card" role="dialog" aria-modal="true"
    aria-labelledby="deleteConfirmTitle" aria-describedby="deleteConfirmMessage">
    <h2 id="deleteConfirmTitle">删除这个会话？</h2>
    <p id="deleteConfirmMessage">相关记录将被删除，此操作不可撤销。</p>
    <button id="cancelDeleteButton" type="button">取消</button>
    <button id="confirmDeleteButton" type="button">删除会话</button>
  </section>
</div>
```

交互要求：

- 模态框固定在视口中央，带回退遮罩；
- 打开时焦点落在“取消”；
- 支持 Tab 循环；“取消”和“删除会话”均可键盘操作；
- `Escape` 关闭模态框并恢复触发按钮焦点；
- 关闭模态框时清除待删除会话 ID。

## 6. 事件处理

在 `bindEvents()` 中为 `els.historyList` 增加：

```javascript
els.historyList.addEventListener('click', (event) => {
  const deleteButton = event.target.closest('[data-delete-session-id]');
  if (deleteButton) {
    event.preventDefault();
    event.stopPropagation();
    openDeleteConfirm(deleteButton.dataset.deleteSessionId);
    return;
  }

  const openButton = event.target.closest('[data-session-id]');
  if (openButton && !openButton.disabled) {
    openSession(openButton.dataset.sessionId);
  }
});
```

点击三点按钮或删除菜单时，要阻止事件冒泡，避免触发会话切换。

建议点击页面其他区域时关闭所有已展开的 `.history-more[open]`，并支持 `Escape` 关闭。

## 7. CSS

新增：

- `.history-row`：保持现有历史卡片外观；
- `.history-open`：占据主要宽度，透明按钮，沿用原历史项排版；
- `.history-more`：右侧固定操作区；
- `.history-more > summary`：三点按钮，隐藏默认 marker，提供 hover、focus-visible；
- `.history-menu-popover`：绝对定位菜单，深色表面、边框、阴影；
- `.history-delete`：危险操作样式，默认使用 warning 色，不使用大面积高饱和红色；
- `.history-row:has(.history-more[open])`：菜单打开时提升层级；
- `.delete-confirm-modal`：固定在视口中央的全屏遮罩层；
- `.delete-confirm-card`：居中确认卡片，含危险操作图标、标题、说明和按钮；
- `.delete-confirm-actions`：右对齐的“取消 / 删除会话”操作区；
- `.delete-confirm-cancel`、`.delete-confirm-submit`：普通取消按钮与危险确认按钮的焦点、悬停和禁用状态；
- 窄屏下仍要保留三点按钮，不让标题溢出遮挡；
- 删除菜单不能被左侧栏滚动容器裁切，必要时提高层级或使用固定定位。

## 8. 状态与可访问性

必须覆盖：

- 历史列表加载中；
- 删除请求中；
- 用户取消确认；
- 删除成功；
- 删除失败；
- 删除当前会话后自动切换；
- 删除最后一个会话后自动创建空白会话；
- 键盘打开三点菜单；
- Escape 关闭菜单；
- 焦点有清晰描边；
- 删除按钮有可读的 `aria-label`。

## 9. 验收标准

- 每个历史会话项右侧显示三点图标；
- 点击三点图标只打开菜单，不切换会话；
- 菜单中显示“删除”；
- 未确认时不会发送 DELETE 请求；
- 确认后对应会话从历史列表中消失；
- 当前会话被删除后自动打开剩余最近会话；
- 删除最后一个会话后自动创建新会话；
- 删除失败不会破坏当前页面；
- 现有历史加载、切换、新建、消息、证据、artifact 和 Trace 功能不回归；
- `pytest`、`ruff`、`mypy`、`node --check` 通过。
