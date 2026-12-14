# BioInsight 桌面端 UI 优化交接文档

> 用途：新开对话后，依据本文件继续优化 BioInsight 的真实桌面端界面。
>
> 更新时间：2026-12-08
> 项目目录：`D:\Programs\BioInsight`
> 当前阶段：真实前端已实现并连接后端 API；已完成布局重构（应用菜单并入标题栏、移除底部状态栏、固定单行输入框、菜单悬停切换）与石墨黑暗色主题改造。
> 本文件只保留与 UI 设计、交互、视觉和界面实现直接相关的内容。

---

## 1. 交接范围与信息优先级

### 1.1 本文件包含

- UI 设计目标与产品定位
- 已确认的桌面端布局、视觉系统和交互方案
- 当前真实前端代码的位置与职责
- 当前真实 API 对接范围
- 已识别但尚未处理的界面细节
- 后续修改时必须遵守的约束和用户偏好
- 尚未解决、需要产品或技术决策的问题

### 1.2 本文件不展开

- Agent 内部规划、检索和回答生成算法
- PubMed / NCBI 工具实现细节
- 数据库、评测数据和测试 fixture 的实现
- 与本轮 UI 优化无关的后端架构讨论
- 任何 `.env`、API Key、请求头或私有思维链内容

### 1.3 信息优先级

后续修改时按以下顺序判断：

1. **真实运行代码**：`src/bioinsight/ui/desktop/`
2. **UI 需求文档**：`docs/06-ui-design-requirements.md`
3. **静态设计参考**：`docs/ui-desktop/`
4. 本交接文档中的设计结论和待办

`docs/ui-desktop/` 中的 HTML/CSS/JS 是静态设计稿，不是实际运行代码。静态稿仅用于视觉参考、截图参考和交互参考，不要把它误认为当前线上实现。实际修改应优先落在 `src/bioinsight/ui/desktop/`。

---

## 2. UI 设计目标与需求

### 2.1 产品定位

BioInsight 是一个基于 PubMed 文献与 NCBI RefSeq 序列的生物医学检索 Agent。界面不是普通聊天网页，也不是营销落地页，而是一个：

> **证据优先、可追溯、适合研究阅读与多轮追问的桌面工作台。**

用户需要在同一个工作区内完成：

- 用自然语言提出研究问题；
- 查看 Agent 的执行状态、澄清问题和错误；
- 阅读结构化回答；
- 核验 PMID、DOI、RefSeq accession、来源和检索时间；
- 展开文献摘要；
- 下载 cDNA FASTA；
- 查看默认次级的 Trace；
- 继续多轮追问和物种切换。

### 2.2 核心设计目标

1. **证据优先**：回答、引用、原始文献和序列来源必须形成清晰的阅读路径。
2. **桌面工作台**：使用窗口标题栏、内嵌应用菜单、可折叠分栏、内部滚动区和检查器，而不是营销网页式大 Hero 或单列聊天页面。
3. **研究可读性**：长文本、文献元数据和序列标识符要适合持续阅读和核对。
4. **状态透明**：加载、等待澄清、部分完成、无证据、失败和下载失败都要有明确表达。
5. **视觉克制**：专业、可信、清晰，不使用夸张的 AI 装饰和过度彩色化。
6. **安全边界**：界面不得展示 API Key、环境变量、完整请求头、异常堆栈或私有思维链。

### 2.3 必须覆盖的功能区域

| 功能 | UI 需要承载的内容 |
|---|---|
| API 状态 | 在线 / 连接中 / 离线、环境标签、重试入口 |
| 会话 | 创建会话、当前会话信息、会话 ID、后续可扩展的历史入口 |
| 提问 | 多行输入、发送、快捷键提示、发送中禁用和防重复提交 |
| 回答 | 结构化正文、状态标签、引用、来源和检索时间 |
| PubMed 文献 | 标题、PMID、DOI、期刊、日期、摘要展开、原文链接 |
| RefSeq 序列 | accession、来源、长度、checksum、物种、FASTA 下载 |
| 证据检查器 | 本轮证据、引用来源、上下文摘要、来源完整性 |
| Trace | 默认次级展示，支持加载、刷新、空状态和失败状态 |
| 异常状态 | API 离线、请求失败、等待澄清、无证据、部分完成、下载失败 |
| 多轮上下文 | 保留历史消息，支持指代追问和物种切换 |

### 2.4 布局需求

整体采用桌面应用式的结构：标题栏内嵌应用菜单，下面是三栏工作区。

```text
窗口标题栏：品牌 · 会话/视图/帮助 · 窗口控制
┌──────────────┬──────────────────────────────┬──────────────────┐
│ 左侧工作区   │ 中央研究记录                 │ 右侧证据检查器   │
│ 新建会话     │ 任务头 + 消息 + 结果卡片     │ 证据 / Trace     │
│ 当前会话     │                              │                  │
│ 检索范围     │                              │                  │
│ 快捷问题     ├──────────────────────────────┤                  │
│ 安全提示     │ 底部输入区（固定单行）        │                  │
└──────────────┴──────────────────────────────┴──────────────────┘
```

布局原则：

- 中央研究记录是唯一主视觉焦点；
- 左侧工作区负责会话、范围、快捷问题和安全提示，“新建会话”是左栏顶部的主操作；
- 右侧证据栏负责来源核验和 Trace，不应抢占主阅读区；
- 左右栏可折叠，中间区域自适应；
- 各区域内部独立滚动，页面本身不产生横向溢出；
- 输入区固定在中央工作区底部；
- 应用菜单位于标题栏内，不单独占用一行；
- 不设底部状态栏，窗口垂直空间全部留给工作区。

### 2.5 中央内容排列需求

用户消息：

- 靠右，宽度受控；
- 使用深青绿半透明背景，不使用高饱和主色大面积填充；
- 仅显示用户原始问题，不混入系统状态。

助手回答：

- 靠左，使用深色文档式阅读面板，而不是强聊天气泡；
- 依次呈现身份/状态、回答正文、引用摘要、文献卡片、序列卡片；
- 关键标识符使用等宽字体；
- 引用键与右侧证据项可以联动定位。

文献卡片：

- 单列、标题优先；
- PMID、DOI、期刊、日期清晰可扫读；
- 摘要按需展开；
- 摘要不可用或原文链接缺失时有明确状态。

序列卡片：

- accession、来源、长度、checksum 使用等宽字体；
- FASTA 下载按钮独立且明确；
- 下载中、下载失败和可重试性有独立反馈；
- 窄宽度下元数据自动换行，不挤压缩小。

输入区：

- 固定在中央工作区底部；
- 输入框保持固定单行高度，内容超出时在框内滚动，始终显示最后一行；
- 输入框不会因长文本撑高边框，也不会挤出下方提示行。

### 2.6 状态与反馈需求

必须覆盖以下状态：

| 状态 | UI 预期 |
|---|---|
| 首次进入 | 欢迎语、产品能力提示、推荐问题、输入框；不伪造示例结果 |
| API 离线 | 中央错误页说明服务不可用并提供重试；标题栏不再常驻状态灯 |
| 请求处理中 | 助手区域内显示加载状态，发送按钮和输入框防止重复提交 |
| 等待澄清 | 警告提示卡，保留原问题，说明需要补充什么 |
| 部分完成 | 显示“部分结果”，列出缺失项、失败原因和可重试性 |
| 无证据 | 明确显示没有可用于回答的证据，不生成无来源结论 |
| 请求失败 | 显示错误码、可理解说明和重试建议，不显示堆栈 |
| FASTA 下载失败 | 保留序列卡片，toast 提示失败原因（内联错误码待补） |
| Trace 加载失败 | 保留重试入口，不破坏主回答阅读 |

### 2.7 响应式与可访问性需求

设计基准：

- 主设计尺寸：1440 × 900；
- 兼容尺寸：1024 × 768；
- 桌面端优先，窄屏只做必要降级。

要求：

- 不得出现页面级横向溢出；
- 主要操作在 1024 宽度下仍然可达；
- 键盘焦点必须有清晰描边；
- 重要状态必须同时使用颜色、文字和图标，不能只靠颜色；
- 正文与背景满足 WCAG AA 对比度；
- 支持和检查键盘快捷键；
- 动效控制在 150–200 ms，加载骨架可以使用更长循环，但不能持续闪烁干扰阅读。

---

## 3. 已确认的设计方案或结论

### 3.1 设计方向已确定

整体风格定位为：

> **“证据优先的科学工作台”**

视觉关键词：

> 专业、克制、可信、清晰、可追溯、轻量、有研究感。

已确认的功能与视觉匹配关系：

- PubMed 阅读 → 深色阅读面板、单列文献卡片、充足行高；
- NCBI 序列 → 等宽 accession、长度、checksum、独立下载按钮；
- 带来源回答 → 正文、引用、来源、检索时间分层；
- 多轮对话 → 保留上下文，但助手内容不压缩成聊天气泡；
- Trace → 放在右侧次级栏目，默认不与主回答争夺注意力；
- 生物医学属性 → 克制的青绿色和极少量 DNA 线稿，不使用大面积装饰性 DNA 动画。

已明确放弃的方向：

- 营销网站式 Hero、落地页和大幅宣传文案；
- 普通聊天软件式单列气泡界面；
- 大面积紫色渐变、霓虹光晕、玻璃拟态；
- 巨大机器人头像、AI 光斑、漂浮装饰；
- 文献、序列和 Trace 全部堆叠在同一个聊天气泡中；
- 仅靠颜色表达成功、警告和错误。

### 3.2 桌面结构已确定

当前界面使用桌面应用外壳：

- 窗口标题栏（品牌 + 应用菜单 + 窗口控制占位）；
- 左侧工作区；
- 中央研究记录（任务头 + 消息区 + 输入区）；
- 右侧证据检查器。

应用菜单已合并进标题栏，不再有独立菜单栏；底部状态栏已移除，工作区直达窗口底边。

当前交互已实现：

- 左右面板折叠；
- 左右分隔线拖拽调整宽度；
- 键盘方向键调整面板宽度；
- 证据 / Trace 标签切换；
- 文献摘要展开；
- 点击引用定位右侧证据，点击证据项反向定位中央卡片；
- 应用菜单：点击开合、展开时悬停相邻菜单直接切换、Esc 或点击外部关闭；
- 新建会话按钮位于左栏顶部，横向铺满；
- 输入框固定单行高度，超长内容在框内滚动；
- 复制任务 ID / 会话 ID；
- 快捷键：
  - `Ctrl / Cmd + N`：新建会话
  - `Ctrl / Cmd + L`：聚焦输入框
  - `Ctrl / Cmd + B`：显示 / 隐藏左侧栏
  - `Ctrl / Cmd + Shift + B`：显示 / 隐藏右侧证据栏
  - `Esc`：关闭应用菜单

当前实际尺寸：

- 应用窗口 `min(1400px, 100vw - 40px)` × `min(860px, 100vh - 40px)`，圆角 16 px；
- 标题栏 40 px，内含品牌、三个菜单和窗口控制；
- 无独立菜单栏、无底部状态栏；
- 左侧栏默认 248 px，可拖拽 190–330 px；
- 右侧栏默认 320 px，可拖拽 260–430 px；
- 中央区最小内容宽度 560 px；
- 左右栏折叠后各保留 44 px 恢复条；
- 中央任务头约 76 px；
- 输入框固定 32 px 单行，输入区整体约 60–70 px；
- 左右面板分隔条 4 px；
- 窗口宽度 ≤ 1180 px 时外边距 12 px，列宽压缩为 208 / 1fr / 268。

### 3.3 视觉系统已确定

当前实现使用石墨黑分层表面，唯一主强调色为提亮的 Scientific Teal；标题栏使用极轻的金属渐变。

#### 核心颜色

| 角色 | 当前色值 |
|---|---|
| 桌面背景 | `#07090A`（叠加弱径向渐变） |
| 窗口背景 | `#0E1113` |
| 主内容面 | `#15191B` |
| 次级表面 | `#101415` |
| 提升表面 | `#1A1F21` |
| 标题栏 | `#1A1F21 → #0F1314` 渐变 |
| 主色 Scientific Teal | `#37AE92` |
| 主色悬停 | `#4AC6A9` |
| 主色浅底 | `rgba(55,174,146,.14)` |
| 主色文字 Ink | `#061411` |
| 辅助色 Evidence Blue | `#86AECB` |
| 主文本 | `#E3E9E7` |
| 次级文本 | `#A2ADAA` |
| 弱化文本 | `#7D8886` |
| 边框 | `rgba(255,255,255,.08)` |
| 强边框 | `rgba(255,255,255,.15)` |
| 成功 | 前景 `#5FC79A` / 背景 `rgba(95,199,154,.13)` |
| 警告 | 前景 `#DFA552` / 背景 `rgba(223,165,82,.13)` |
| 错误 | 前景 `#E8796D` |
| 信息 | 前景 `#8BB6D6` / 背景 `rgba(139,182,214,.12)` |
| 焦点 | `#4FD3B2` |

使用原则：

- 主色用于主按钮、品牌强调、重点链接和焦点态；青绿实心按钮上的文字与图标使用 `--primary-ink`，不用纯白；
- 证据蓝用于来源、信息提示和辅助链接；
- 文献和序列卡片使用深色面 + 1 px 半透明白边，不使用重阴影；
- 重要状态同时使用颜色、文字和图标；
- 语义色全部降饱和，禁止荧光色和纯白大色块。

#### 字体

界面字体：

```css
"Microsoft YaHei UI", "Noto Sans SC", "Source Han Sans SC",
"Segoe UI Variable Text", "Segoe UI", sans-serif
```

数据字体：

```css
"Cascadia Mono", "SFMono-Regular", Consolas, monospace
```

使用规则：

- 中文正文优先使用中文字体；
- PMID、DOI、accession、checksum、任务 ID、Trace 字段使用等宽字体；
- 中文标题保持正常字距，不使用夸张字距或全大写装饰；
- 当前实现正文约为 14 px，行高约 1.65–1.75；
- 当前实现最小可见文字约为 12 px；
- 字重以 400、500、600 为主，不使用 800/900。

说明：需求文档中曾给出正文 15 px、页面主标题 28 px 等更大规格；当前实际桌面实现为了信息密度和 1024 宽度兼容，已整体压缩。后续修改应先确认是继续维持紧凑桌面密度，还是回到更宽松的阅读规格。

#### 间距、圆角与图标

- 使用 4 px 基础间距节奏；
- 常用间距：4 / 8 / 12 / 16 / 24 px；
- 卡片之间约 16 px；
- 区域之间约 24 px；
- 按钮、输入框、卡片圆角以 8–12 px 为主；
- 图标统一使用 SVG 线性图标，常规描边约 1.5 px；
- 阴影只用于窗口、悬浮菜单和固定输入区，避免多层浮卡堆叠；
- 动效以 150–200 ms 为主，避免持续脉冲、漂浮和弹跳。

### 3.4 证据联动已确定为产品签名

当前界面使用类似 `E1` / `A1` 的证据键：

- 回答中的引用编号与右侧证据项对应；
- 点击正文引用会滚动并高亮右侧对应证据项；
- 点击右侧证据项会反向滚动并高亮中央对应的文献 / 序列卡片；
- 右侧栏折叠时点击引用不会自动展开，需要手动恢复（见 5.11）；
- 这是 BioInsight 区别于通用聊天界面的重要视觉和行为签名，后续优化不要轻易移除。

### 3.5 已确认的真实数据与 API 范围

实际前端已同源连接 FastAPI：

- 页面地址：`http://127.0.0.1:8000/app/`
- 根路径 `/` 重定向到 `/app/`；
- 前端由 FastAPI `StaticFiles` 提供，因此没有 CORS 问题。

已连接接口：

| 功能 | 接口 |
|---|---|
| API 状态 | `GET /health` |
| 创建会话 | `POST /sessions` |
| 发送问题 | `POST /sessions/{session_id}/messages` |
| 获取任务上下文 | `GET /tasks/{task_id}` |
| 获取 Trace | `GET /tasks/{task_id}/trace` |
| 下载 FASTA | `GET /artifacts/{artifact_id}` |

已实现：

- 自动创建会话和新建会话；
- 真实 Agent 消息发送；
- 回答、文献、PMID、DOI、摘要；
- RefSeq 序列、来源、长度、checksum；
- FASTA 下载；
- 证据检查器与引用定位；
- Trace 加载与刷新；
- 错误、超时、等待澄清状态；
- 左右面板折叠、拖拽调整宽度和键盘快捷键。

---

## 4. 当前代码地图与运行方式

### 4.1 真实运行前端

```text
D:\Programs\BioInsight\src\bioinsight\ui\desktop\
├── index.html
├── styles.css
├── app.js
├── favicon.svg
└── assets\
    └── brand-mark.png
```

职责：

| 文件 | 职责 |
|---|---|
| `index.html` | 窗口、标题栏（含应用菜单）、三栏结构、Inspector、SVG 图标符号 |
| `styles.css` | 设计 token、布局、组件、状态、响应式规则和视觉优化覆盖 |
| `app.js` | API 客户端、消息渲染、证据、文献、序列、Trace、下载、折叠和拖拽 |
| `favicon.svg` | 浏览器标签页图标 |
| `assets/brand-mark.png` | 界面内品牌标记（512×512，标题栏、欢迎卡、回答署名共用） |

后端挂载位置：

```text
src/bioinsight/api/app.py
```

核心挂载逻辑：

```python
desktop_ui_dir = Path(__file__).resolve().parents[1] / "ui" / "desktop"
app.mount(
    "/app",
    StaticFiles(directory=desktop_ui_dir, html=True),
    name="desktop-ui",
)
```

打包配置：

```toml
[tool.setuptools.package-data]
bioinsight = ["ui/desktop/*"]
```

### 4.2 启动 API 与查看界面

```powershell
.\.venv\Scripts\python.exe -m uvicorn bioinsight.main:app --reload
```

打开：

```text
http://127.0.0.1:8000/app/
```

健康检查：

```text
http://127.0.0.1:8000/health
```

### 4.3 修改后的验证命令

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check src tests scripts
```

UI 修改后至少检查：

- 1440 × 900；
- 1024 × 768；
- 空状态；
- 正常结果；
- Trace；
- API 离线或错误状态；
- 页面无横向溢出。

### 4.4 参考文件

- UI 需求文档：`docs/06-ui-design-requirements.md`
- 静态设计说明：`docs/ui-desktop/README.md`
- 静态设计截图：
  - `docs/ui-desktop/unslop-empty.png`
  - `docs/ui-desktop/unslop-result.png`
  - `docs/ui-desktop/unslop-trace.png`
  - `docs/ui-desktop/unslop-compact.png`

注意：`docs/ui-desktop/` 是早期静态设计稿，其中的 `index.html` 仍包含 API 状态胶囊和底部状态栏，与当前实现不一致，只作历史视觉参考，不要照着改真实前端。

---

## 5. 待优化的界面细节

以下内容按 2026-12-08 的实际实现校准并按优先级整理。已解决项保留条目并标注，方便追溯；后续新对话可以逐项挑选，不需要一次全部完成。

### P0：曾发现的实现问题（本轮已处理）

#### 5.1 工具栏按钮高度笔误（已解决）

`.toolbar-button` 已统一为 32 px 高度，任务头在 1440 与 1024 宽度下均正常，无需再处理。

#### 5.2 样式文件的分段结构（部分收敛）

`styles.css` 目前分为：Design tokens、Window shell、Three-pane workspace、Conversation、Composer、Evidence inspector、Live desktop workspace、Responsive behavior。早期独立的 Unslop 覆盖段已并入上述分段，颜色仍只来自 `:root` token。

仍需注意：`Live desktop workspace` 段会覆盖部分基础组件样式，改动前先确认最终生效规则，避免继续追加新的覆盖层。

#### 5.3 1024 宽度下右侧证据栏是否应默认收起

需求文档曾建议：

- ≥ 1440 px：完整三栏；
- 1024–1439 px：右侧证据栏收起为抽屉。

当前实现主要通过手动折叠控制，在较窄尺寸下仍可能同时显示三栏。需要确认最终策略：

- 保持三栏但压缩宽度；
- 或在中窄宽度自动收起右侧栏；
- 或改为抽屉式 Inspector。

#### 5.4 点击目标尺寸与紧凑桌面密度存在冲突

需求文档建议交互目标最小 40 × 40 px，但当前大量图标按钮、发送按钮和菜单高度为 28–32 px。需要决定：

- 保持视觉紧凑，但扩大透明点击热区；
- 还是直接增大按钮；
- 或仅对关键操作满足 40 px 目标。

### P1：主要界面体验优化

#### 5.5 标题栏窗口控制仍是占位

当前最小化、最大化、关闭按钮仍为禁用视觉占位，提示文案为“桌面包装层中可用”。菜单位置调整后这一状态未变，需要决定：

- 如果继续作为浏览器内的桌面式工作台：隐藏或弱化这些按钮；
- 如果后续接入 Electron / Tauri：改为真实窗口控制；
- 不要继续保留看起来可点但实际无行为的按钮。

#### 5.6 会话历史与恢复入口不足

当前左侧只有当前会话信息，没有完整历史列表。需要决定是否增加：

- 最近会话列表；
- 会话标题和时间；
- 当前会话选中态；
- 新建会话入口；
- 刷新后恢复会话。

这可能涉及后端会话列表接口，不能只做静态 UI。

#### 5.7 菜单范围（交互已完成，范围待定）

菜单位于标题栏内，共“会话 / 视图 / 帮助”三组，已支持点击开合、悬停切换、Esc 与点击外部关闭，快捷键单行右对齐。仍未确定的是是否扩展“文件 / 检索 / 设置”等完整桌面菜单；未实现项应保持隐藏，不要保留空入口。

#### 5.8 长回答与结果卡片的阅读层级

需要继续优化：

- 回答首段、正文、引用摘要、文献卡片、序列卡片的层级；
- 长回答的段落间距和最大阅读宽度；
- 文献标题与 PMID/DOI 的扫读效率；
- 摘要展开后的阅读体验；
- 多篇文献和多个序列时的纵向节奏；
- 回答中关键结论是否足够突出但不使用夸张卡片。

#### 5.9 Trace 的信息密度

当前 Trace 使用步骤列表和 `<pre>` 文本块。需要优化：

- 工具调用是否按步骤分组；
- 状态、耗时、重试次数是否更容易扫读；
- 原始文本块是否默认折叠；
- Trace 为空、加载中、加载失败时是否保持清晰；
- 右侧栏较窄时是否避免横向滚动。

#### 5.10 序列卡片窄宽度适配

当前元数据可能采用四列网格。中央区在 1024 或侧栏展开时可能不足，需要确认：

- 窄宽度改为两列；
- accession、长度、checksum 的换行规则；
- 下载按钮是否置底；
- 来源链接与检索时间的换行。

#### 5.11 证据检查器与引用联动的边界状态

需要检查：

- 点击引用时右侧栏已折叠，是否自动展开或给出提示；
- 证据项不存在时如何反馈；
- 切换到 Trace 后点击引用是否回到证据标签；
- 证据计数和右侧列表是否始终同步；
- 空证据、无引用和部分结果时是否不会显示误导性数字。

#### 5.12 加载状态是否足够“阶段化”

后端当前没有流式事件接口，Agent 执行期间只能显示加载骨架。需要在不伪造进度的前提下优化：

- 明确当前是“正在检索”还是“正在整理结果”；
- 避免让用户误以为真实进度百分比；
- 发送期间禁用输入、发送和新建会话；
- 超时和失败后给出恢复路径。

### P2：视觉打磨与一致性

#### 5.13 标题栏统一（基本完成）

- 菜单已并入标题栏，独立菜单栏与底部状态栏均已删除；
- 菜单字号 14 px、间距 6 px，hover 与展开态一致；
- 仍需检查品牌标识、副标题与右侧窗口控制（当前为禁用占位）的视觉权重是否协调。

#### 5.14 字号、字重和圆角一致性

- 菜单快捷键已统一为单行、右对齐，菜单项不再折行；
- 菜单内链接的默认下划线已移除；
- 仍需复查是否存在 550 等非标准字重，以及不同区域圆角与阴影层级是否统一；
- 统一以 `:root` token 和 06 文档 2.4 / 2.5 为准。

#### 5.15 空状态与推荐问题

当前已有欢迎语、能力标签和三个推荐问题。继续优化时检查：

- 首屏是否能立即识别“生物医学文献与序列检索”；
- 推荐问题是否覆盖文献、序列、多轮追问三类场景；
- DNA 元素是否只作为轻量品牌线索，而不是装饰主视觉；
- 空状态是否避免看起来像通用 AI 聊天首页。

#### 5.16 中英文混排与文案

- 保留中文为主要界面语言；
- PMID、DOI、RefSeq、FASTA、Trace 等专业术语可保留英文；
- 状态、按钮、空状态和错误文案保持同一语气；
- 避免营销式口号和过度拟人化表达；
- 所有失败状态说明“发生了什么、是否可重试、下一步做什么”。

---

## 6. 相关约束与偏好

### 6.1 用户明确偏好

- 界面必须是**桌面端工作台形态**，不是普通 Web 网页；
- 用户会先看整体设计样稿，再要求真实 UI 开发；
- 当前阶段已经进入真实代码修改阶段，不是只做静态图；
- 后续会逐项修改 UI 细节，因此每次改动应尽量局部、可回退、易验证；
- 中文沟通；
- 不要重新引入早期被放弃的网页型设计；
- 不要用复杂装饰掩盖信息层级问题。

### 6.2 必须遵守的功能约束

- 保留真实 API 对接；
- 保留证据检查器；
- 保留 Trace；
- 保留 FASTA 下载；
- 保留文献和序列结果展示；
- 不改变现有 API 合约，除非用户明确要求并同步后端；
- 不删除或修改现有 Streamlit 界面，除非用户明确要求；
- 不把静态稿示例数据当成真实运行数据；
- 不显示凭据、异常堆栈、完整请求头或私有思维链。

### 6.3 视觉约束

不要使用：

- 紫色渐变主视觉；
- 霓虹光晕；
- 玻璃拟态大面积铺底；
- 巨大机器人头像；
- 过度卡通化图标；
- 大面积高饱和小卡片；
- 装饰性伪进度条；
- 持续脉冲、漂浮或弹跳动画；
- 仅靠颜色表达状态。

应当保持：

- 石墨黑分层表面；
- 提亮的 Scientific Teal 作为唯一主强调色，青绿实心按钮使用深色文字；
- 证据蓝作为辅助信息色；
- 细边框、留白和字号层级；
- 等宽字体展示可核验标识符；
- 克制的 SVG 线性图标；
- 清晰键盘焦点和可理解的错误状态。

### 6.4 尺寸与验证约束

- 主验证尺寸：1440 × 900；
- 次验证尺寸：1024 × 768；
- 不允许页面级横向滚动；
- 重要内容在 1024 下不可被截断；
- 修改后必须运行测试和 lint；
- 如修改动态交互，至少手动验证空状态、结果状态和 Trace；
- 若修改 API 请求逻辑，应额外验证真实 `/health` 和 `/app/` 可访问。

### 6.5 Git 与文件约束

当前工作区存在未提交修改和未跟踪文件。已知包括：

- `README.md`
- `pyproject.toml`
- `src/bioinsight/api/app.py`
- `tests/integration/test_api.py`
- `docs/05-agent-functional-test.md`
- `docs/06-ui-design-requirements.md`
- `docs/ui-desktop/`
- `src/bioinsight/ui/desktop/`

后续不要擅自执行 `git reset`、`git checkout -- .` 或删除未跟踪文件。UI 修改前先确认当前 diff，避免覆盖用户已有内容。

---

## 7. 未解决的问题

以下问题尚未形成最终结论，需要在新对话中根据用户优先级决定：

1. **最终桌面包装方式**
   - 继续使用 FastAPI 同源提供的浏览器工作台？
   - 还是增加 Electron / Tauri 独立桌面外壳？
   - 当前标题栏窗口控制只是占位，最终形态尚未确定。

2. **会话历史是否需要产品化**
   - 当前只显示当前会话；
   - 刷新页面会创建新会话；
   - 是否增加历史列表、恢复、重命名和删除，需要后端接口配合。

3. **中窄宽度下 Inspector 的默认行为**
   - 1024–1439 px 下右侧栏默认展开还是收起？
   - 收起时是保留 44 px 恢复条，还是改为抽屉/浮层？

4. **40 × 40 px 点击目标与桌面紧凑密度的取舍**
   - 需求规范与当前实现存在冲突；
   - 需要决定通过扩大热区、增大控件，还是仅在关键按钮上满足。

5. **执行过程是否要阶段化展示**
   - 后端目前没有流式事件接口；
   - 是否值得新增接口，或继续使用诚实的非进度型加载状态。

6. **菜单体系的最终范围**
   - 菜单已并入标题栏，并支持点击 / 悬停切换；
   - 是否需要文件、检索、设置等完整桌面菜单；
   - 还是维持当前精简菜单并隐藏未实现功能。

7. **静态设计稿是否继续维护**
   - `docs/ui-desktop/` 与真实运行代码是两套文件；
   - 后续是否只保留真实代码，还是同步维护静态参考稿。

8. **外部服务完整真实链路**
   - 部分 UI 状态曾通过 mock API / Playwright 验证；
   - 外部 DeepSeek、PubMed、NCBI 的完整真实检索链路仍需在合适环境下复测；
   - 这不是纯 UI 问题，但会影响错误状态和加载状态的真实性验证。

---

## 8. 下一轮 UI 优化验收清单

修改完成后逐项检查：

- [ ] 首屏仍然一眼可识别为生物医学文献与序列检索工具，而不是通用聊天机器人。
- [ ] 中央研究记录仍是主视觉焦点，左右栏没有抢夺注意力。
- [ ] 回答结论、引用、PMID、DOI、accession 和检索时间无需展开 Trace 即可看到。
- [ ] 文献卡片和序列卡片视觉可区分，但属于同一套设计语言。
- [ ] 证据键 `E1 / A1` 与右侧证据栏联动正常。
- [ ] 等待澄清、无证据、部分完成、失败和 API 离线状态都有独立表达。
- [ ] FASTA 下载中、下载成功和下载失败都有反馈。
- [ ] 空状态、加载状态、结果状态、Trace 状态均无布局跳动或内容遮挡。
- [ ] 1440 × 900 无横向溢出。
- [ ] 1024 × 768 无横向溢出，主要操作可达。
- [ ] 键盘焦点可见，快捷键不冲突。
- [ ] 页面不暴露凭据、请求头、堆栈或私有思维链。
- [ ] `pytest` 和 `ruff` 通过。
- [ ] 没有误改 Streamlit 界面或后端 API 合约。

---

## 9. 新对话启动提示词

可将下面内容直接粘贴到新对话：

```text
项目位于 D:\Programs\BioInsight。
请继续优化 BioInsight 桌面端 UI，先阅读：

- docs/07-ui-optimization-handoff.md
- docs/06-ui-design-requirements.md
- docs/ui-desktop/README.md
- src/bioinsight/ui/desktop/index.html
- src/bioinsight/ui/desktop/styles.css
- src/bioinsight/ui/desktop/app.js

当前实际运行的前端位于 src/bioinsight/ui/desktop/，
由 FastAPI 同源挂载到 http://127.0.0.1:8000/app/。

当前结构：标题栏内嵌“会话 / 视图 / 帮助”菜单（无独立菜单栏），下方为三栏工作区
（左栏含新建会话 / 当前会话 / 检索范围 / 快捷问题，中央为任务头 + 消息区 + 固定单行输入框，
右侧为证据检查器），没有底部状态栏。docs/ui-desktop/ 是早期静态参考稿，已落后于真实实现，
以 src/bioinsight/ui/desktop/ 为准。

设计方向是“证据优先的科学工作台”，桌面应用形态，不是普通网页。
必须保留真实 API 对接、证据检查器、Trace、FASTA 下载、文献与序列结果展示，
不要删除或修改现有 Streamlit 界面，除非我明确要求。

请先总结当前界面存在的问题和修改计划，再开始改代码。
每次修改后验证 1440×900 和 1024×768，并运行：
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check src tests scripts

当前工作区有未提交修改和未跟踪文件，不要执行 git reset、git checkout -- . 或删除文件。
```

---

## 10. 改动记录（2026-12-08）

### 10.1 布局重构

本轮只修改 `src/bioinsight/ui/desktop/` 下的 `index.html`、`styles.css`、`app.js`，未改动 API 合约与 Streamlit 界面。

- 菜单并入标题栏：删除独立 `.menubar` 行，`.menu-groups` 移入 `.titlebar-main`，标题栏保持 40 px。
- 删除底部状态栏与标题栏 API 状态胶囊；健康检查仍保留，失败时只在中央错误页提示。
- “新建会话”从顶栏移到左栏 `.left-content` 顶部，整宽显示。
- 输入框改为固定 32 px 单行：去掉纵向内边距，行高等于框高，超出内容在框内滚动，始终贴底显示最后一行。
- 应用菜单交互：点击开合、展开时悬停相邻菜单直接切换、Esc 关闭、点击外部关闭、点击菜单项收起。
- 菜单弹层 `min-width` 调整为 240 px 并禁止折行，快捷键统一右对齐；菜单内链接去掉默认下划线。
- 验证：`pytest -q` 152 项通过，`ruff check src tests scripts` 通过；浏览器实测 1440 级宽度与更窄视口均无水平溢出，菜单、输入框、引用联动正常。

### 10.2 暗黑主题

- `:root` 设计 token 全量替换为石墨黑体系，新增 `--primary-ink`；标题栏使用轻微金属渐变，窗口增加 1 px 内高光，桌面背景叠加极弱径向渐变。
- 清理 5 处硬编码白色表面：icon-button hover、toolbar-button、引用条、evidence-item hover、trace-mark。
- 青绿实心按钮的文字与图标改用 `--primary-ink`，保证亮青底上的对比度。
- `index.html` 的 `color-scheme` 改为 `dark`。
- 验证：页面无大面积白色表面，菜单、证据栏、输入框均为深色；`ruff check` 通过，`pytest -q` 152 项通过。

### 10.3 动态神经背景

- 新增 `src/bioinsight/ui/desktop/neural-bg.js`：与 Vue 版 `<NeuralBg />` 等效的 vanilla 实现，抖动网格布点的聚簇节点 + 发光连线 + 沿连线游走的光点；加法混合（`lighter`）产生电光感；ResizeObserver 自适应窗口尺寸，支持 `prefers-reduced-motion` 降级与页面隐藏时暂停；脚本自举初始化，不依赖 app.js。
- `.app-window` 内新增 `<canvas class="neural-bg">`（`z-index: 0`、`pointer-events: none`），标题栏与工作区 `z-index: 1`，画布只在窗口边框内可见。
- 左栏、右栏、中央区与标题栏改为半透明表面（`--window-glass` 0.80、`--surface-subtle-glass` 0.86、标题栏渐变 0.92），光效轻微透出，前景可读性不受影响。
- 视觉参数通过 `window.NEURAL_BG_CONFIG` 配置，默认值与 Vue 组件 props 一致：`hue` 0–360（默认 200）、`saturation` 0–1（默认 0.8）、`chroma` 0–1（默认 0.6，控制连线与光晕强度）。需要更接近视频的深蓝紫时可把 `hue` 调到 220–230。
- 验证：画布尺寸随窗口与 DPR 自适应，3×3 分区中 8/9 有光效，动画持续推进，无 JS 错误；`ruff check` 通过，`pytest -q` 152 项通过。

### 10.4 GlowBorder 发光边框

- 新增 `src/bioinsight/ui/desktop/glow-border.js`，复刻 Inspira UI 的 GlowBorder：`borderRadius` 10、`borderWidth` 2、`duration` 10s、`color1 #A07CFE`、`color2 #FE8FB5`、`color3 #FFBE7B`，通过 CSS 变量注入并复用 `.glow-border` 覆盖层。
- 样式使用 `padding` + 双重 `linear-gradient` 遮罩（`mask-composite: exclude` / `-webkit-mask-composite: xor`）挖空内部，只保留 2 px 环；`radial-gradient` 背景 300% 尺寸，`background-position` 在 0%/50%/100% 间往返，10s linear infinite。
- 应用窗口接入该组件：`GlowBorder.mount(appWindow, { borderRadius: 16 })`，圆角取窗口实际值；同时移除窗口原有 1 px 静态描边与顶部内高光，避免出现第二条线。
- 演示页：`docs/ui-desktop/glow-border-demo.html`，纯黑背景、500 px 高容器、72 px 渐变文字，可直接双击浏览器打开。
- 验证：计算样式确认 padding 2px、圆角 16px、背景 300% 300%、动画 10s linear infinite、`pointer-events: none`、覆盖层与窗口矩形完全重合；`ruff check` 与 `pytest -q` 通过。

### 10.5 RippleButton 点击涟漪

- 新增 `src/bioinsight/ui/desktop/ripple-button.js`，复刻 Inspira UI / Magic UI 的 RippleButton：`rippleColor #add8e6`、`duration 600`；click 时按 `getBoundingClientRect()` 以点击点为圆心生成正圆，直径等于按钮长边，每个圆独立 `append` 并在动画结束后移除。
- 样式：`.has-ripple` 开启 `overflow: hidden`、`user-select: none` 与 `isolation: isolate`；`.ripple-layer` 绝对定位 `inset: 0`、`pointer-events: none`；裸文本自动包成 `.ripple-text` 并置于 `z-index: 1`，涟漪层为 0；动画 `rippling` 由 600ms ease-out 从 `scale(0)` 扩散到 `scale(2)` 并淡出。
- 接入范围：`.command-button`、`.send-button`、`.prompt-shortcut`、`.toolbar-button`、`.trace-action`、`.download-button`，采用文档级事件委托，动态渲染的按钮（如 Trace 面板重绘后的按钮）也能生效。
- 演示页：`docs/ui-desktop/ripple-button-demo.html`（纯黑背景、白边按钮、点击点涟漪）。
- 修复：发送与 Trace 按钮的 click 处理器会在事件冒泡到 document 前同步设置 `disabled`，旧版委托因判断 `button.disabled` 而跳过，导致无涟漪；现已移除该判断（禁用按钮本身不会派发 click），改为以 `:scope > .ripple-layer` 是否存在来判断是否需要 prepare。
- 修复：Trace 按钮原本由 `renderTrace` / `renderTraceEmpty` 用 `innerHTML` 生成，刷新会销毁涟漪层；现改为 `#panel-trace` 内的静态按钮，加载态只更新 `.ripple-text` 文案，按钮节点不再被替换。
- 静态资源通过 `?v=` 查询参数标记版本（当前 `20261208r6`），避免浏览器继续使用缓存中的旧脚本。
- 禁用态反馈：禁用按钮不会派发 click，甚至可能不参与命中测试；`init` 额外监听 `pointerdown`（捕获阶段），先按 `closest` 判断，命中不到时再按坐标在所有匹配按钮中查找被禁用的那个，找到后只播涟漪、不触发业务动作。右击（`button !== 0`）忽略。
- 注意：`click` 处理器不能再判断 `button.disabled`——Trace 与下载按钮会在自身的 click 回调里同步禁用自己，判断会把正常点击也拦掉；同一次按压的去重改用 `WeakMap` 记录 pointerdown 时间戳，800ms 内不重复播放。

### 10.6 检查器卡片悬停动效

- 作用对象：`.summary-cell`（任务状态四宫格）、`.evidence-item`（本轮引用）、`.trace-block`（工具调用 / 模型用量 / 消息记录）、`.welcome-copy`（欢迎主卡片）、`.welcome-prompts`（「可以这样开始」卡片）、`.history-row`（左栏历史会话）。
- 悬停时卡片内容子元素 `translateX(8px)`，边框过渡到 `rgba(255,255,255,0.2)`，阴影使用 Tailwind `shadow-xl` 数值；统一 200ms `cubic-bezier(0.4, 0, 0.2, 1)`，全部由纯 CSS `:hover` 驱动，无 JS。
- 卡片没有头部占位块，因此不存在呼吸 / 脉冲动画；`.evidence-item.active` 悬停时保留主色边框。
- 验证：悬停证据项与 Trace 数据块时子元素 `transform` 为 `matrix(1,0,0,1,8,0)`、边框 `rgba(255,255,255,0.2)`、阴影非 none，相邻卡片保持 `none`；三者 `animationName` 均为 none。
- 修复：下载 FASTA 按钮改用固定的 `.ripple-text` 标签并冻结宽度，下载态只替换文案，不再用 `innerHTML` 整块重建，避免尺寸跳动并保住涟漪层。
- 验证：涟漪中心与点击点误差 0px、直径等于按钮长边、连点产生多个独立圆、900ms 后全部移除、按钮高度无变化、文字层级在涟漪之上、无控制台错误；发送与 Trace 按钮在同步禁用、面板重绘场景下均能完整播放，`ruff check` 与 `pytest -q` 通过。

### 10.7 品牌图标替换

- 新增 `src/bioinsight/ui/desktop/assets/brand-mark.png`：由 DNA 双螺旋向上过渡为节点网络的暗色图标（青绿发光、深色方块底）裁切并锐化到 512×512，保留主体图案、收紧留白，保证 24 px 下仍可辨认。
- 三处品牌标记统一改为 `<span class="…"><img class="brand-mark" src="assets/brand-mark.png" alt="" aria-hidden="true"></span>`：标题栏 `.window-logo`、欢迎卡 `.welcome-mark`、回答署名 `.assistant-mark`。
- `styles.css`：三处容器去掉 `--primary` 实心青底与 `color: --primary-ink`，改为 `display: block` + `overflow: hidden` + 圆角裁切；`.brand-mark` 统一 `100% × 100%`、`object-fit: cover`，并加 1 px 内描边 `rgba(255,255,255,0.1)` 以便在深色标题栏中与背景分离；欢迎卡标记尺寸由 38×40 调整为 40×40。
- 移除 `.window-logo .icon`、`.assistant-mark .icon`、`.welcome-copy .welcome-mark .icon` 三条已失效的图标尺寸规则；`#i-dna` 符号仍用于左栏「切换到小鼠同源基因」快捷项。
- 静态资源版本号同步更新为 `styles.css?v=20261208r10` 与 `app.js?v=20261208r10`。
- 验证：1440×900 下标题栏标记可辨认、圆角与描边一致，欢迎卡与回答署名使用同一张资源；`ruff check` 与 `pytest -q` 通过。


---

### 10.8 按 app-craft-clear 收敛材质与视觉纪律（2026-12-14）

- 依据 skill `app-craft-clear`（V5C）执行深色分支，22 项门禁从 `45/100（3 FAIL / 5 WARN）` 提升到 `100/100（0 FAIL / 0 WARN）`；审计主目标为 `styles.css`（`index.html` 外链样式，单文件审计不适用）。
- 合规底座：字体栈改为 `"Noto Sans SC", "Source Han Sans SC", sans-serif` 与 `"Cascadia Mono", "Cascadia Code", ui-monospace, monospace`，移除微软雅黑 / Segoe UI / Consolas；两处 `100vh` 改 `100dvh`；`viewport` 补 `viewport-fit=cover`；`body` 增加 `-webkit-tap-highlight-color: transparent` 与 `font-variant-numeric: tabular-nums`；新增 `--sp-1…--sp-8` 空间令牌（与旧 `--space-*` 并存）；按钮类补 `:active { transform: scale(.985) }`。
- 材质分家：`--inner-tint` 承托卡片内嵌元素（引用行、来源标签去实线框）；顶部菜单、会话三点菜单、刻度预览卡、回底按钮、删除弹窗的背景统一引用 `--glass-ink / --glass-ink-strong`，任务标题栏与右侧证据栏保留原有渐变与半透明底；上述七个表面加 `.glass-grain` 叠 2% 物理微噪点（`feTurbulence`，`z-index:-1` 垫在内容之下）；`.app-window` 底层叠 4% 柔光颗粒。
- 表镜按钮：`.command-button`、`.toolbar-button`、`.send-button` 用 `::before` + `mask-composite: exclude` 切 1 px 45° 亮棱，`pointermove` 事件委托 + rAF 合帧写入 `--mx/--my`，悬停时棱线提亮并出现指针追光；仅 `(hover: hover) and (pointer: fine)` 生效。
- 背景与发光：`neural-bg.js` 默认参数改为 `hue 188 / saturation 0.45 / chroma 0.40`；GlowBorder 三色改为深翡翠 `#2F8F7C` → 亮翡翠 `#4FD3B2` → 冷青 `#6FE3C4`，组件 API 与 10s 往返动画机制不变，仅换参。
- 视觉对齐：`.evidence-item` 网格列 22 → 24 px（与 24 px `.evidence-key` 对齐）；`.record-row` 列 22 → 24 px、`.record-index` 20 → 24 px，分割线改为 `background-position: 36px 100%` 从文字轴起笔；胶囊按钮 `padding-bottom: 1px`；`.pane-heading` 与 `.inspector-title` 标题 13/14 → 15 px；`.menu-groups`、`.record-topline` 间距归一到 8 px。
- 无障碍：`@media (prefers-reduced-transparency: reduce)` 与 `[data-reduce-transparency="true"]` 双通道回落 `#12181A` 实色并去噪点；「视图」菜单新增「降低透明度」开关（`role="menuitemcheckbox"`，本地记忆，未设置时显示「跟随系统」）；`prefers-reduced-motion` 扩展覆盖 GlowBorder、涟漪与卡片右移。
- 验证：Chrome CDP 实测 1440×900——`fontFamily` 为 Noto Sans SC、`fontVariantNumeric` 为 `tabular-nums`、窗口高 860 px、右侧栏 `blur(16px) saturate(1.3)`、任务头 `blur(18px)`、菜单 `blur(20px)`、预览卡 `blur(24px)`、噪点层 `opacity 0.04`、按钮棱 `mask-composite: exclude` 且 `padding-bottom: 1px`；悬停按钮 `--mx/--my` 正确写入且追光生效；开关切换后 `[data-reduce-transparency]` 为 true、右栏背景 `rgb(18, 24, 26)`、`backdrop-filter: none`、噪点 0；`horizontalOverflow` 为 0，控制台 0 报错；`ruff check` 与 `pytest -q` 全绿（156 passed）。
- 修复：`.glass-grain` 只保留 `isolation: isolate`，不再声明 `position`。早先给它加 `position: relative` 会以同权重、靠后的顺序覆盖 `.menu-popover`（fixed）与 `.rail-preview`（fixed）的定位，导致菜单弹层退回文档流：展开「视图」时 `.menu-groups` 宽度由 172 px 撑到 366 px，「帮助」从 x=270 跳到 x=464，菜单项左右乱跳。现仅为本身无定位的 `.task-header`、`.right-pane`、`.delete-confirm-card` 补 `position: relative`；实测弹层 `position: fixed`、菜单组宽度与三项 x 坐标展开前后不变、会话三点菜单仍为 `absolute`、噪点层 opacity 0.04 正常渲染。
- 未改动：`?v=` 资源版本参数由外部流程维护；后端契约、Streamlit 页面、会话列表信息量、刻度轨逻辑均未触碰。

## 11. 一句话交接

> 继续把 BioInsight 打磨成一个专业、克制、可追溯的桌面科研工作台：中央回答负责讲清结论，右侧证据负责证明结论，Trace 负责解释过程，所有修改都不能破坏真实 API 和现有功能。