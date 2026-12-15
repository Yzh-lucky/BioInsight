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
- 中央研究记录（消息区 + 输入区）；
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
- 左栏会话三点菜单：复制任务 ID（无 task 时置灰）/ 删除会话；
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
- 中央区无独立任务头，标题与状态分别落在左栏会话条目、消息卡状态行与右栏概览；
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
- 修复：`.glass-grain` 只保留 `isolation: isolate`，不再声明 `position`。早先给它加 `position: relative` 会以同权重、靠后的顺序覆盖 `.menu-popover`（fixed）与 `.rail-preview`（fixed）的定位，导致菜单弹层退回文档流：展开「视图」时 `.menu-groups` 宽度由 172 px 撑到 366 px，「帮助」从 x=270 跳到 x=464，菜单项左右乱跳。现仅为本身无定位的 `.task-header`、`.right-pane`、`.delete-confirm-card` 补 `position: relative`；实测弹层 `position: fixed`、菜单组宽度与三项 x 坐标展开前后不变、会话三点菜单此时仍为 `absolute`（见 10.9 改为 body 层 fixed）、噪点层 opacity 0.04 正常渲染。
- 未改动：`?v=` 资源版本参数由外部流程维护；后端契约、Streamlit 页面、会话列表信息量、刻度轨逻辑均未触碰。

### 10.9 会话删除菜单脱离滚动容器裁切（2026-12-14）

- 根因：`.history-menu-popover` 是 `.history-more` 的行内绝对定位子元素，而 `.session-history`（`overflow-y: auto`）、`.left-content`（`overflow-y: auto`）、`.left-pane`（`overflow: hidden`）三层都会裁切它。只有一个会话时，列表高度等于行高，`spaceBelow` 与 `spaceAbove` 都约等于列表内边距，旧的 `popover-up` 判断（下不足且上更大才翻转）两边都不成立，浮层只能向下展开并被裁掉，删除按钮覆盖在原会话行下方，点不到。
- 方案：浮层不再依赖列表内的空间，改为挂到 `document.body` 下的 `.history-menu-layer`（`position: fixed; inset: 0; z-index: 60; pointer-events: none`），用触发按钮 `getBoundingClientRect()` 计算视口坐标：默认在按钮下方 4 px，下方放不下翻到上方，最后左右上下都夹紧到 8 px 安全边距内；`.history-menu-portaled` 负责覆盖原有的 `absolute / right / bottom` 定位并恢复 `pointer-events: auto`。
- 相关改动：`closeHistoryMenus()` 同步 `detachHistoryMenu()`，关闭时把节点放回 `.history-more` 并清空内联样式；`renderSessionHistory()` 重绘前先 detach，避免留下孤儿浮层；删除按钮改为 `document` 级事件委托（浮层已不在列表里）；`document` 捕获阶段监听 `scroll`、`window` 监听 `resize` 时收起菜单，避免固定坐标和会话项错位；移除 `.popover-up` 规则。
- 验证：Chrome CDP 1440×900 实测——单会话时浮层父节点为 `history-menu-layer`、矩形完整落在视口内、`elementFromPoint` 命中 `history-delete`（未被覆盖）、点击后删除确认弹窗正常弹出且浮层清空；视口压到 350 px 高时浮层自动翻到按钮上方（`popover.bottom 302 < anchor.top 306`）仍在视口内；`node --check` 通过。

### 10.10 玻璃质感与层级 P0 收口（2026-12-14）

- 问题：面板透明度漂到 0.84–0.92，玻璃背后又是一块近黑画布，`backdrop-filter` 模糊的是一层纯色，所以只有“半透明黑块”没有玻璃。诊断数据：改前中央空白区亮度标准差约 0.6–1.0。
- 背景光场：`.app-window` 底层改为 145° 单向柔光 + 两团径向光斑（`rgba(55,174,146,.16)` @16% 4%、`rgba(79,211,255,.11)` @86% 96%）+ 原 4% 颗粒；`neural-bg.js` 默认参数 `chroma 0.40 → 0.62`、`saturation 0.45 → 0.50`，hue 188 不变（该画布已于 10.14 整体移除，仅保留静态光场）。
- 面板梯度：标题栏 0.92 → 渐变 0.56/0.52/0.50 + `blur(24px) saturate(140%)`；左栏 0.90 → 0.48 + `blur(30px) saturate(140%)`；中栏 0.84 → 0.58 + `blur(20px) saturate(135%)`；右栏 0.62 → 0.50 + `blur(26px) saturate(145%)`。同视线内仍是面板 1 层 + 任务头 1 层，未超过 2 层限制。
- 厚度与浮起：窗口阴影改为 `0 0 0 1px rgba(255,255,255,.06)` + 近距 `0 2px 8px` + 远距 `0 40px 100px`；面板补 `inset 0 1px 0 rgba(255,255,255,.10~.12)` 顶部内高光与侧栏左侧亮线。
- 分隔线：`.splitter` 背景改透明，`::before` 画 1 px 受光亮线 + 1 px 暗线，悬停时亮线换 `rgba(79,211,178,.42)`；删除已无引用的 `--splitter-active` 令牌。
- 回退：`@supports not (backdrop-filter)` 与 `prefers-reduced-transparency` / `[data-reduce-transparency]` 三处同步补上标题栏、左栏、中栏，回退到 `--window` / `--surface-subtle` / `--glass-solid` 实色，噪点归零。
- 验证（Chrome CDP 1440×900）：计算样式实测标题栏、左栏、中栏、右栏分别为 0.56/0.48/0.58/0.50，blur 24/30/20/26；中央空白区亮度标准差由 0.6–1.0 提升到 1.1–3.4；`horizontalOverflow` 0；降低透明度开关下三个面板均回落 `rgb(18,24,26)` 且 `backdrop-filter: none`；会话三点菜单仍挂 body 层、`elementFromPoint` 命中删除按钮，无回归。

### 10.11 玻璃层级 P1：卡片去实色与浮层材质（2026-12-14）

- 卡片：`.welcome-copy` `#161c1f` → `rgba(22,28,31,.38)`、`.welcome-prompts` → `rgba(16,21,24,.42)`、`.assistant-report` → `rgba(22,28,31,.42)`、`.trace-block` → `rgba(22,28,31,.3)`、`.evidence-item` → `rgba(22,28,31,.34)`、`.composer-box` → `rgba(22,28,31,.55)`；全部补 `inset 0 1px 0 rgba(255,255,255,.07~.10)` 顶部内高光，不加 `backdrop-filter`。
- 行级：`.welcome-prompt` 由 `--surface-translucent` 改 `rgba(255,255,255,.03)`，hover 改白 7% 叠加，避免 0.72 实色压在 0.42 卡片上形成“贴纸条”。
- 输入区：`.composer` 容器 `--surface-soft` → `rgba(15,20,22,.5)`；`:focus-within` 阴影改为外焦点环 + 内高光并存。
- 浮层：`--glass-ink` 0.72 → 0.66、`--glass-ink-strong` 0.78 → 0.70；菜单、会话菜单、刻度预览统一 `blur(28px) saturate(150%)`，内高光 0.06 → 0.14；`--shadow-popover` 换双层 `0 2px 6px rgba(0,0,0,.35)` + `0 24px 56px rgba(0,0,0,.55)`。
- 任务头：渐变 0.78/0.66 → 0.66/0.58，`blur(18px)` → `blur(22px)`，补 `inset 0 -1px 0 rgba(0,0,0,.22)` 下暗边。
- 验证（Chrome CDP 1440×900）：六类卡片与输入框计算样式命中上述 alpha；菜单浮层 `rgba(18,23,25,.7)` + `blur(28px) saturate(1.5)` + 双阴影；`horizontalOverflow` 0；无 JS 报错。降低透明度回退沿用 10.10 的实色规则，卡片本身不参与模糊所以回退只影响面板与浮层。

### 10.12 玻璃层级 P2：交互态与噪点收口（2026-12-14）

- 大卡片 hover 提亮：`.welcome-copy` 0.38 → `rgba(34,42,46,.46)`，`.welcome-prompts` → `rgba(30,38,42,.48)`，补 `background-color` 200ms 过渡；回答卡与证据/会话等密集列表不加 hover 提亮，避免阅读时持续发亮。
- 修复 hover 丢高光：原 hover 的 `box-shadow` 会整体覆盖卡片顶部内高光，现统一改为 `0 20px 25px -5px` + `0 8px 10px -6px` + `inset 0 1px 0 rgba(255,255,255,.12)` 三层并存。
- 输入框：`:focus-within` 增加 `inset 0 0 0 1px rgba(255,255,255,.14)`，与外层 2px 焦点环形成“玻璃开口”的双层边界。
- 噪点：浮层（菜单、会话菜单、刻度预览、删除确认卡）`::after` 由 0.04 降到 0.025；右侧面板与任务头保持 0.04，继续压制大半径光斑的色带。
- 明确不做：Electron `backgroundMaterial: acrylic` / macOS `vibrancy`。需要透明窗口、重做窗口阴影与最大化行为，并影响截图录屏，收益与风险不匹配。
- 验证（Chrome CDP 1440×900）：hover 后 `.welcome-copy` 背景为 `rgba(34,42,46,.46)`、边框 `rgba(255,255,255,.2)`、阴影含内高光；输入框聚焦阴影含 `inset 1px` 白线；`::after` 噪点浮层 0.025、面板与任务头 0.04；无 JS 报错。

### 10.13 修复顶部菜单错位：backdrop-filter 会创建 fixed 包含块（2026-12-14）

- 现象：点「会话 / 视图 / 帮助」后，下拉菜单整体右移约 250 px、下移约 40 px，正好等于左栏宽度和标题栏高度。
- 根因：10.10 把 `backdrop-filter` 直接加在 `.titlebar` 与 `.center-pane` 上。按 CSS Filter Effects 规范，该属性会让元素成为 `position: fixed` 后代的包含块，`positionMenuPopover()` 用视口坐标写的 `left/top` 因此被解释为相对面板的坐标。中栏同理会带偏 `.rail-preview`（fixed + 视口坐标）。
- 修复：模糊下沉到伪元素——`.titlebar::before` / `.center-pane::before` 绝对定位铺满、`z-index: -1`、承载 `backdrop-filter`，容器只保留 `isolation: isolate` 与半透明底色。容器本身不再产生包含块，fixed 浮层恢复视口定位，玻璃观感不变。
- 回退：`prefers-reduced-transparency` 与 `[data-reduce-transparency]` 两处补充关闭 `.titlebar::before` / `.center-pane::before` 的 `backdrop-filter`；`@supports not (backdrop-filter)` 无需改动，伪元素同样不受支持。
- 验证（Chrome CDP 1440×900）：菜单 `left 150` 与按钮 `left 150` 对齐、`top 63 = bottom 55 + 8`；`.titlebar` / `.center-pane` 的元素级 `backdrop-filter` 为 `none`，`::before` 分别为 `blur(24px) saturate(1.4)` / `blur(20px) saturate(1.35)`；`.scroll-bottom-button` 为 absolute 不受影响。

### 10.14 移除神经背景画布，改纯静态光场（2026-12-14）

- 改动：删除 `<canvas class="neural-bg">`、`neural-bg.js` 及其引用与 `.neural-bg` 样式；`<canvas>` 的 `z-index: 0` 层不再存在，窗口底层只剩 `.app-window` 的静态渐变光场 + 4% 颗粒。
- 影响：不再有每帧 `requestAnimationFrame` 重绘与 Canvas 合成，空闲态 CPU/GPU 占用下降；玻璃质感依赖的亮度差仍由 145° 柔光与两团径向光斑提供，面板透明度、模糊与噪点参数保持不变，观感为“静止的玻璃”而非“流动的电光”。
- 回退与替代：`prefers-reduced-motion` 中原有的画布暂停逻辑随之失效（已无画布）；`docs/06` 的「动态神经背景」段落同步改为「静态光场」，参数说明（hue/saturation/chroma）一并删除。
- 验证：页面无 `.neural-bg` 节点、控制台无 `NeuralBg is not defined` 类报错；`.app-window` 的 `background-image` 仍含三层渐变 + 颗粒；菜单、会话菜单、刻度预览的定位与模糊无回归。

### 10.15 输入框改为参考图式一体玻璃框（2026-12-14）

- 结构：`.composer-actions` 从框外移入 `.composer-box` 内，改为两行网格——输入行 `grid-column: 1 / -1`，第二行左为上下文标签与快捷键提示、右为发送键；发送键从右上角移到工具行右端。
- 材质：容器 `border-radius: 14px`、`background: rgba(9,12,14,.78)`（比面板更深，而非更亮）、`backdrop-filter: blur(20px) saturate(140%)`、`border: 1px rgba(255,255,255,.14)`、`box-shadow` 近距 `0 2px 8px` + 远距 `0 18px 48px` + 顶部内高光 0.14 + 底部内暗边 0.3；宽度 `min(860px, 100%)` 居中。
- 底栏：`.composer` 去掉 `border-top` 实线，背景改 `linear-gradient(180deg, transparent, rgba(7,9,10,.55) 60%)`，让输入框从“底栏的一部分”变成浮层。
- 发送键：32 px 方形青绿 → 30 px 圆形；静默态 `rgba(255,255,255,.05)` + 16% 白边，可用态 `#f2f6f4` 白底深色箭头，hover 纯白；白色实心态下隐藏表镜亮棱（`::before`）与指针追光，避免边缘发灰。
- 聚焦：由 2 px 青色描边改为白色 26% 边框 + 3 px `rgba(79,211,178,.1)` 淡青光晕，保持可辨认的键盘焦点。
- 验证（Chrome CDP 1440×900）：容器 792×88、圆角 14 px、底色与 blur 命中；工具行确在框内、发送键与工具行同轴、位于输入行下方；输入文字后 `.is-ready` 生效，实测 `rgb(242,246,244)` 底 + `rgb(10,13,15)` 图标；聚焦边框 `rgba(255,255,255,.26)` 且含 3 px 青光晕；`horizontalOverflow` 0。

### 10.16 输入框随内容自适应高度，上限 8 行（2026-12-14）

- 需求：输入框由固定单行改为按内容行数增高，最多显示 8 行；超出后隐藏较早内容，支持鼠标滚轮回看。
- 实现：`.composer textarea` 去掉 `height: 32px` / `line-height: 32px`，改为 `min-height: 36px`、`max-height: 194px`（8 × 22 px 行高 + 上下 7 px 内边距）、`line-height: 22px`、`overflow-y: hidden`。`app.js` 新增 `syncComposerHeight()`：先把高度置 `auto` 读出 `scrollHeight`，再夹到 `max-height`；内容超出时把 `overflow-y` 切成 `auto`，否则保持 `hidden`。`syncSendButtonState()` 与 `syncComposerScroll()` 都会调用它，覆盖键入、草稿切换、快捷问题填充、发送后清空四条路径。
- 滚动：`syncComposerScroll()` 在重算高度后把 `scrollTop` 钉到 `scrollHeight`，新输入的行始终可见；超限后用户可用滚轮上翻（`overscroll-behavior: contain` 防止滚动穿透到消息列表）。
- 验证（Chrome CDP 1440×900）：1 行高 36 px、4 行 102 px、12 行封顶 194 px 且 `overflow-y: auto`；12 行时 `scrollTop 84 = scrollHeight 278 - clientHeight 194`，滚轮上滚后 `scrollTop` 回到 0，可查看首行；容器整体高度随内容从 92 px 增至 250 px。

### 10.17 移除中栏任务标题栏，复制任务 ID 迁入会话菜单（2026-12-14）

- 需求：删掉中栏顶部整块任务标题栏；把其中的「复制任务 ID」并入左栏历史会话的三点菜单，与「删除」并列；两项使用同一套玻璃按钮外观。
- 结构调整：`index.html` 删除整个 `<header class="task-header glass-grain">`（标题、状态徽章组、复制按钮）；`.center-pane` 的网格由三行改为 `minmax(0, 1fr) auto`，消息区直接顶到标题栏下方；`.task-header / .task-heading / .task-title` 规则与 `--task-header-bg` 令牌一并删除，`.task-badges` 与 `.badge` 保留（助手消息卡状态行仍在使用）。
- JS 清理：移除 `els.taskTitle / taskBadges / copyTaskButton` 及其监听；`updateTaskHeader` 改名 `updateTaskSummary`，只维护 `state.taskTitleText / state.sessionStatus` 并调用 `updateSessionUi()`；从涟漪初始化与指针追光选择器中移除 `.toolbar-button`。
- 数据流：复制项直接取 `/sessions` 返回的 `SessionSummary.latest_task_id`，不额外请求会话详情；`renderSessionHistory()` 在浮层内渲染 `<button data-copy-task-id>`，无 task 时带 `disabled`；`document` 级委托命中后调用 `copyText(id, '任务 ID')` 并 `closeHistoryMenus()`。
- 菜单样式：此前 `.history-menu-action` 在 HTML/JS 里已使用但 CSS 缺失，按钮呈浏览器默认灰底、2 px 白边、0 圆角。现补 `.history-menu-action`：`height 32px`、`padding 0 10px`、`1px solid var(--border)`、`border-radius 8px`、`background rgba(255,255,255,.04)`、`color var(--text-secondary)`、13 px 左对齐、160 ms 过渡；hover 边框提亮并升到 7% 白底、文字转 `--text`；disabled `opacity .55`。`.history-delete` 只覆盖 `color: var(--danger)` 与 hover 的 `--danger-bg`，容器规格与复制项完全一致。浮层 `min-width 104 → 136px`、`display: grid`、`gap: 4px`（原 4 px padding 形成的内边距保留）。
- 验证（Chrome CDP 1440×900，headless）：DOM 无 `.task-header`，`.center-pane` 网格为 `608px 116px` 两行，`horizontalOverflow` 0，控制台 0 异常，样式表内无 `task-header / toolbar-button` 残留规则；浮层仍挂在 `.history-menu-layer`（136×78，完整在视口内）；两项 computed style 均为 `32px` 高、`1px rgba(255,255,255,.06)` 边框、`8px` 圆角、`rgba(255,255,255,.04)` 底，复制项文字 `rgb(170,180,177)`、删除项 `rgb(232,121,109)`；点击复制后 toast 为「任务 ID已复制」、菜单自动收起、读回剪贴板内容与 `latest_task_id` 完全一致；点击删除弹出原确认弹窗，取消后正常关闭且会话未受影响；`node --check` 通过。
- 资源版本：`styles.css` 与 `app.js` 的 `?v=` 升到 `20261214r41`。

### 10.18 中栏对话区改为内缩圆角面板（2026-12-14）

- 需求：把中栏对话区（消息滚动区，不含输入框）由通栏矩形改为圆角四边形。
- 实现：`.conversation-scroll` 加 `margin: 10px 10px 6px`、`border-radius: 14px`、`1px solid rgba(255,255,255,.1)`、`background: rgba(20,26,29,.42)`、`inset 0 1px 0 rgba(255,255,255,.08)`；不新增 `backdrop-filter`，玻璃感由外层 `.center-pane` 的模糊层透出，同视线仍只有面板一层模糊，符合 ≤2 层限制。
- 刻度轨对齐：轨道原为 `left: 16px`（相对中栏），面板内缩 10 px 后改为 `left: 26px`，保持与面板左边缘 16 px、与正文 5 px 的原有间距；轨道上下位置仍由 `layoutMessageRail()` 依据 `.conversation-scroll` 的 `getBoundingClientRect()` 计算，面板内缩后自动跟随（实测轨道在面板内上下各 16 px）。
- 布局影响：`.center-pane` 网格仍为 `minmax(0, 1fr) auto` 两行，面板高度 = 第一行减去上下 margin；回底按钮的 `bottom` 由 `layoutScrollBottomButton()` 按滚动区底边动态计算，无需改 JS；内容宽度改为“栏宽 − 20 px”，`.message-list` 的 860 px 上限与居中不变。
- 窄屏断点：≤1180 px 的 `.conversation-scroll` 原本把 `padding-left` 压到 16 px，刻度轨（26–58 px）会压在正文首列上；现将该断点左内边距固定回 52 px，正文与轨道保持 5 px 间距，实测 1024 px 宽下 `textLeft 287 / railLeft 250` 不再重叠。
- 验证（Chrome CDP 1440×900，headless）：中栏 806×724，面板 786×592 @ (282,70)，左右各内缩 10 px，圆角 14 px，输入框顶边 676 与面板底边 662 之间留 14 px；刻度轨 x=298（面板内 16 px）、高 560，正文首块 x=335，与轨道尾部留 5 px；`horizontalOverflow` 0，控制台 0 异常；放大截图复核四角圆角与边框清晰可辨。
- 资源版本：`styles.css?v=20261214r43`。

### 10.19 对话区顶部滚出内容渐进模糊消失（2026-12-14）

- 需求：滚轮向下滚动时，滚出视口的内容在对话区顶部边缘渐进模糊并淡出，而不是被面板边缘硬切。
- 结构：`.center-pane` 内新增 `<div class="conversation-fade" aria-hidden="true">`，与 `.conversation-scroll` 同级，绝对定位 `top/left/right: 10px`（对齐内缩面板）、`height: 72px`、`z-index: 4`、`pointer-events: none`，上方圆角 `14px 14px 0 0` 与面板一致。
- 材质：底色 `rgba(20,26,29,.9)` + `backdrop-filter: blur(8px)`，纵向 `mask-image: linear-gradient(180deg,#000 0%,rgba(0,0,0,.7) 38%,transparent 100%)`。遮罩同时作用于底色与模糊结果，所以越靠近边缘越模糊越不可见，形成渐变消失而不是一刀切。
- 动态：`syncConversationFade()` 按 `scrollTop > 8px` 给 `.center-pane` 加 `is-scrolled`，渐隐层用 180 ms 透明度过渡显隐；在滚动 rAF 回调、消息渲染后、欢迎态渲染后各调用一次，避免切会话或回到顶部时残留。停在顶部时内容完全清晰。
- 取舍：只用一层模糊叠加（面板模糊 + 渐隐层模糊 = 2 层，符合同视线 ≤2 层的纪律）；没有用 reduce 方案叠多层不同半径的 backdrop-filter。实测滚动条不会被遮罩截断（Chrome 滚动条绘制在内容之上的独立层），因此不需要横向遮罩，也不引入 `mask-composite`。
- 无障碍：`prefers-reduced-transparency` 与 `[data-reduce-transparency="true"]` 两处为该层关掉模糊、底色提升到 `rgba(18,24,26,.97)`，仍保留渐隐但不再模糊。
- 验证（Chrome CDP 1440×900，headless）：渐隐层 786×72 与面板左上角完全对齐，`border-radius 14px 14px 0 0`、`z-index 4`；`scrollTop=0` 时 `is-scrolled=false / opacity 0`，`scrollTop=260/300` 时 `opacity 1`；自动滚到会话底部时同样显示；计算样式 `backdrop-filter: blur(8px)`；降低透明度开关下 `backdrop-filter: none`、底色 `rgba(18,24,26,.97)`；控制台 0 异常，`horizontalOverflow` 0。
- 资源版本：`styles.css?v=20261214r44` 与 `app.js?v=20261214r44`。

### 10.20 消除三栏边界的割裂感（2026-12-14）

- 现象：左栏／中栏、中栏／右栏两条边界看起来像“三个盒子拼起来”，右侧尤其明显。
- 根因有三层：① `.splitter::before` 画了 1 px `rgba(255,255,255,.1)` 亮线 + 1 px 暗线，在近黑界面上像金属框；② 三栏玻璃参数不一致——左 `rgba(18,24,27,.48)`/blur 30、中 `rgba(12,15,17,.58)`/blur 20、右 `rgba(13,17,18,.5)`/blur 26，明度与模糊同时跳变；③ 右栏另带 `inset 1px 0 0 rgba(255,255,255,.05)` 左边缘高光，与分隔条白线并排成双线；④ 上一轮的圆角对话卡左右内缩 10 px 加 10% 白边，在缝旁又添了第二条竖线。
- 方案：新增统一令牌 `--pane-glass: rgba(15,20,23,.52)`，`--window-glass` 与 `--surface-subtle-glass` 直接引用它；三栏背景统一为 `--pane-glass`，模糊统一 `blur(24px) saturate(140%)`；`.splitter::before` 默认 `background: transparent`（4 px 透明区自然透出底层形成暗折痕），仅 hover / `:focus-visible` 时出现 1 px 翡翠线；删除右栏多余的内侧左高光，只保留顶部高光；对话卡四边内缩 10 → 6 px、边框 10% → 5% 白，`.conversation-fade` 同步改 `top/left/right: 6px`，刻度轨 `left: 26 → 22px` 保持 16 px 内距。
- 回退一致性：`@supports not (backdrop-filter)` 中原先左/右栏用 `--surface-subtle`、中栏用 `--window`，会重新出现明度断层；现统一回落到 `--glass-solid`。
- 取舍：没有做“三栏浮动圆角卡片”（栏间留缝露背景），因为会牵动折叠恢复条、拖拽热区与 1180 断点；当前方案只改材质与描边，不改变任何布局尺寸。
- 验证（Chrome CDP 1440×900，headless）：三栏计算样式均为 `rgba(15,20,23,.52)` + `blur(24px) saturate(1.4)`，右栏 `box-shadow` 只剩顶部 10% 内高光；两条 `.splitter::before` 的 `background-image` 为 `none`（4 px 宽）；对话卡 `margin 6px`、边框 `rgba(255,255,255,.05)`、圆角 14 px；刻度轨距中栏左边缘 22 px（面板内 16 px）；`horizontalOverflow` 0，控制台 0 异常。
- 资源版本：`styles.css?v=20261214r45`。

### 10.21 工作区与对话区彻底合并（2026-12-14）

- 现象：三栏同材质后，左栏与中栏之间仍能看到竖缝，用户认为仍有割裂。
- 剩余三道痕：① 4 px 分隔条默认透明，透出底层背景形成比两侧更亮/更平的暗槽；② `.left-content` 的原生细滚动条贴在左栏右边缘，与缝并排成两条竖线；③ 对话卡在缝右侧 6 px 处还有一条 5% 白左边框。
- 方案：`.splitter` 背景改 `var(--pane-glass)` 并补 `blur(24px) saturate(140%)`，4 px 从“暗槽”变成玻璃的一部分；`.left-content` 滚动条默认 `scrollbar-color: transparent transparent`、`::-webkit-scrollbar-thumb` 透明，`:hover` 左栏时才恢复 `--scrollbar`；对话卡 `border-left: 0`、`margin: 6px 6px 6px 4px`、`border-radius: 4px 14px 14px 4px`；`.conversation-fade` 同步 `left: 4px`、圆角 `4px 14px 0 0`；刻度轨 `left: 22 → 20px` 保持面板内 16 px。
- 未做：没有把左栏与中栏重构成共用一张卡（方案 C），因为会取消对话区自己的圆角面板，回退两轮前的效果。
- 验证（Chrome CDP 1440×900，headless）：两条 splitter 均为 `rgba(15,20,23,.52)` + `blur(24px) saturate(1.4)`、`::before` 无背景；左栏滚动条 `scrollbar-color` 与 thumb 均为透明；对话卡 `margin 6px 6px 6px 4px`、`border-left 0`、圆角 `4px 14px 14px 4px`；渐隐层 `left 4px`；刻度轨距中栏左边缘 20 px；`horizontalOverflow` 0，控制台 0 异常；放大截图确认交界处无亮线、无暗槽，只剩对话卡极淡的明度过渡。
- 资源版本：`styles.css?v=20261214r46`。

### 10.22 去掉左右栏顶部的 1px 白条（2026-12-14）

- 现象：标题栏下沿之上，左栏与右栏顶部各有一条 1 px 白线，与对话区上边界不一致。
- 根因：`.left-pane` 的 `box-shadow: inset 0 1px 0 rgba(255,255,255,.12)` 与 `.right-pane` 的 `inset 0 1px 0 rgba(255,255,255,.1)`，在两栏顶部各画了一条内高光；标题栏自带的 `border-bottom: 1px rgba(255,255,255,.06)` 与之紧邻，叠成一条明显的白条。
- 方案：左栏只保留窗口左缘的 `inset 1px 0 0 rgba(255,255,255,.05)`，删除顶部内高光；右栏删除整条 `box-shadow`。两栏顶部因此只剩标题栏本身那条 6% 的边界，与对话区上边界一致，避免出现“有的栏有线、有的没有”的不对称。
- 取舍：没有连带删除中栏的顶部内高光——它是用户指认的参照面；三栏同材质后，这条 1 px 线只在中栏存在，但因为上边界已被对话卡的 6 px 顶部间隙与圆角接管，视觉上读作卡片边缘而不是白条。若后续希望完全无线，删除 `.center-pane` 的 `box-shadow` 即可。
- 验证（Chrome CDP 1440×900，headless）：`.left-pane` 计算 `box-shadow` 只剩 `inset 1px 0 0 rgba(255,255,255,.05)`，`.right-pane` 为 `none`；整页截图确认左栏、右栏标题区上方不再有白条；`horizontalOverflow` 0，控制台 0 异常。
- 资源版本：`styles.css?v=20261214r47`。

### 10.23 对话面板与输入框左右对齐（2026-12-14）

- 现象：对话面板与下方输入框左右边缘不齐——面板 `276..1090`（4/6 px 内缩），输入框 `288..1080`（`.composer` 左右 16 px 内边距 + `min(860px,100%)`），两边各差 10–12 px。
- 方案：两者共用同一套宽度公式。`.conversation-scroll` 改为 `width: min(860px, calc(100% - 32px)); margin: 6px auto;`、四边 14 px 圆角、恢复四边 1 px 白 5% 边（不再单独去掉左边框）；`.conversation-fade` 改为 `left: 50%` + 同宽 + `translateX(-50%)`、圆角 `14px 14px 0 0`；刻度轨不再写死 `left`，在 `layoutMessageRail()` 里按面板矩形计算 `scrollRect.left - paneRect.left + 16`，面板居中后仍保持面板内 16 px 内距。
- 为什么不用“把输入框加宽到面板宽度”：`.composer-box` 有 860 px 阅读宽度上限，窗口更宽时输入框会先触顶居中，两者又会错位；共用同一个 `min(860px, 100% - 32px)` 才能在任何宽度下都对齐。
- 验证（Chrome CDP 1440×900，headless）：面板与输入框矩形完全一致 `288..1080 / 792 px`，渐隐层同为 `288..1080`，刻度轨 `left 304`（面板内 16 px）；滚动后渐隐层正常显隐；`horizontalOverflow` 0，控制台 0 异常；`node --check` 通过。
- 资源版本：`styles.css?v=20261214r48` 与 `app.js?v=20261214r48`。

### 10.24 设置抽屉：模型 API、检索与界面语言（2026-12-15）

- 背景：齿轮按钮 `#scopeInfoButton` 此前只是「当前检索范围」的占位按钮，点击弹一句写死的 toast。本轮改为真正的设置入口，并把设置内容落到 `.env`。
- 后端（新增，接口不影响既有契约）：
  - `GET /settings` 返回 `llm.base_url / llm.model / llm.api_key_masked / has_api_key`、`ncbi.email / ncbi.api_key_masked`、`env_file`、`restart_required`；密钥只返回掩码，永不明文回传。
  - `PUT /settings` 接收 `{llm:{base_url,model,api_key}, ncbi:{email,api_key}, verify}`；`api_key` 为 `null`/空串表示保留原值；`verify=true` 时先用 `httpx` 向 `{base_url}/chat/completions` 发一次 `max_tokens=1` 的请求，401/403、404、超时、其它 4xx/5xx 分别给出可读原因，校验失败不写盘。
  - 写盘走 `api/settings_store.py`：逐键替换、保留注释与顺序、原子替换（临时文件 + `os.replace`），写入位置由 `config.writable_env_file()` 决定（设置了 `BIOINSIGHT_DATA_DIR` 就写数据目录的 `.env`，否则写工作目录）。进程内的 `Settings` 是启动快照，因此保存后只能重启生效。
  - 路由单独放在 `api/settings_routes.py`，在 `app.py` 里 `include_router`，不进 `routes.py` 以免该文件继续膨胀。
- 前端：
  - `index.html` 新增 `.settings-scrim` 与 `.settings-drawer`（`role="dialog"`，三个 Tab、五组字段、底部状态与保存/跳过按钮），齿轮按钮换成 `#settingsButton`。
  - `app.js` 新增 `setupSettingsDrawer / openSettingsDrawer / closeSettingsDrawer / activateSettingsTab / loadSettings / saveSettings`，复用已有 `requestJSON` 与 `showToast`；`Esc` 捕获阶段关闭抽屉，避免与菜单、弹窗的按键处理互相干扰。
  - `i18n.js` 为新增文件：字典 + `data-i18n` 标注 + `localStorage` 记忆 + `<html lang>` 同步，`localechange` 事件用于刷新动态文案（如密钥掩码提示）。
  - 抽屉与遮罩都从 `top: 52px` 开始，避免盖住无边框窗口的最小化/最大化/关闭按钮。
- 验证：
  - 单元测试 `tests/unit/test_settings_store.py`：掩码、保留注释与未涉及键、`None` 不落盘、缺失文件自动创建；`ruff check src tests` 全绿；`pytest` 162 项全过。
  - 隔离数据目录（`BIOINSIGHT_DATA_DIR=.tmp-settings-test`）起 8010 端口的 uvicorn：`GET /settings` 返回 `sk-••••abcd`；`PUT` 后 `.env` 中注释、`LLM_PROVIDER`、`BIOINSIGHT_ENV`、`LLM_API_KEY` 均保留，仅 `LLM_MODEL`/`NCBI_EMAIL` 变更；非法邮箱返回 400 且不写盘；探活失败（错误 base URL）返回 400 且不写盘。
  - headless Chrome 1440×900 打开 8010：点击齿轮后抽屉 `950..1430 / 480×848`、`top 52`，字段与掩码提示正确；切到「界面语言」选 English 后标题、Tab、保存按钮、状态文案全部切换且 `html lang=en-US`、`localStorage` 写入；真实保存一次（假 Key）时探活返回 401 并在底部提示，点「跳过校验并保存」后 `.env` 正确写入 `LLM_MODEL=ui-test-model`，控制台 0 异常。
- 注意：开发服务（8000 端口）仍是旧进程，`/settings` 会 404，重启一次 `uvicorn` 才能看到抽屉里的数据；Electron 桌面端保存后也需重启应用（或后续加 sidecar 重启 IPC）。
- 资源版本：`styles.css / app.js / i18n.js` 均为 `?v=20261215r49`。

### 10.25 设置形态由右侧抽屉改为独立设置页（2026-12-15）

- 需求变化：用户认为 480 px 抽屉不适合持续增长的设置项，改为参考图那种「新开一页」——左侧竖向导航 + 右侧内容列 + 左上角返回。
- 改动范围：只换外壳，不动已跑通的逻辑。`GET/PUT /settings`、`loadSettings / saveSettings / i18n`、全部字段 id 保持不变。
  - `index.html`：`.settings-drawer` + `.settings-scrim` 换成 `.settings-page`（`role="region"`、`tabindex="-1"`），内部为 `.settings-nav`（返回按钮 + 三个 `.settings-nav-item`）与 `.settings-main`（标题 + `.settings-group` 卡片 + 底部状态栏）。
  - `app.js`：`setup/open/closeSettingsDrawer` 更名为 `...Page`，去掉遮罩逻辑；打开时 `page.focus()`，避免返回按钮出现焦点描边；Tab 选中改 `aria-current="page"`；设置页在初始化时被挂到 `.app-window` 下（`absolute` 才能以窗口为参照铺满工作区，而不依赖 body 居中算法）。
  - `styles.css`：抽屉/遮罩规则整段删除，换成页面布局；页面底色用实色 `#0c1012`（0.97 半透明会让背后工作台文字透出来）；内容列 `min(720px,100%)`，分组卡片 1 px `--border` + 12 px 圆角 + 白 3% 底。
  - `i18n.js`：新增 `settings.back`、`settings.group.model/search/language` 三组 key。
- 交互：`Esc` 与「← 返回应用」关闭；工作台 DOM 不销毁，输入草稿与滚动位置保留；页面从标题栏下方开始，窗口控制按钮不受影响。
- 验证（隔离数据目录 8010 + headless Chrome 1440×900）：页面矩形 `20,60 / 1400×820`、父节点为 `app-window`；三个导航项点击切换面板 `hidden` 正确；模型页回填 `deepseek-chat` 与掩码提示；点返回后 `page.hidden=true` 且 `.workspace` 仍为 `display:grid`；控制台 0 异常；截图确认无背景透字、无焦点描边。
- 资源版本：`styles.css / app.js / i18n.js` 均为 `?v=20261215r50`。

### 10.26 设置保存改为热更新，无需重启（2026-12-15）

- 背景：`PUT /settings` 只写 `.env`，进程内的 `Settings` 是启动快照（`get_settings` 带 `lru_cache`），所以此前必须重启才能用上新 Key。
- 拆分服务构造（`api/app.py`）：
  - 常驻部分：DB engine、`database_session`、四个 repository、`ArtifactStore`，进程生命周期内复用。
  - 配置相关部分：`_build_agent_stack()` 统一构造 `LLMGateway` + `ToolRegistry`（PubMed×2、NCBI×2）+ `AgentRuntime` + `AnswerComposer`，这五项全部绑定同一份 `Settings`。
  - 新增 `reload_app_services(services)`：`get_settings.cache_clear()` → 重新读取 `.env` → 只重建上述配置相关部分，其余字段用 `dataclasses.replace` 原样带过，返回新的 `AppServices`。
- 路由（`api/settings_routes.py`）：写盘成功后 `request.app.state.services = reload_app_services(...)`，再把新 settings 映射成响应；`restart_required` 字段保留但恒为 `false`，避免破坏接口形状。`reload_app_services` 用函数内延迟导入，因为 `api.app` 在模块加载时已经 include 了本路由，顶层导入会循环。
- 在途任务：`routes.py` 里是 `await services.runtime.run_turn(...)`，runtime 对象在请求开始时就被捕获，所以换掉 `app.state.services` 后，旧请求继续用旧配置跑完，新请求才走新配置——不需要额外的 generation 标记。`LLMGateway` 不持有长连接（每次调用内建 client），旧 gateway 没有资源需要主动关闭。
- 失败兜底：重建抛异常时返回 500 并带「配置已写入，但重新加载失败：<原因>」，提示用户检查配置或重启，避免静默半生效。
- 前端：`i18n.js` 与 `index.html` 里「重启应用后生效」的文案统一改成「保存后立即生效」，`settings.status.saved` 改为「已保存并立即生效。」。
- 验证（隔离数据目录 8010 + 同一进程）：`GET /settings` 初始返回 `deepseek-chat` → `PUT` 改成 `deepseek-reasoner`（`verify=false`）→ 紧接着 `GET /settings` 返回 `deepseek-reasoner`，`restart_required=false`，且 `GET /sessions` 仍 200（DB 会话未被重建）；`ruff check src tests` 全绿，`pytest` 162 项全过（`build_app_services` 重构后既有集成测试未受影响）。
- 资源版本：`styles.css / app.js / i18n.js` 均为 `?v=20261215r51`。

### 10.27 界面语言扩展为整个工作台（2026-12-15）

- 背景：10.24–10.26 的 i18n 只覆盖设置页，用户要求切语种时标题栏、左栏、对话区、右栏一起切换。
- 字典（`i18n.js`）：由 30 余条 `settings.*` 扩到约 190 条，新增 `app.*` 命名空间（`app.menu.*`、`app.left.*`、`app.quick.*`、`app.session.*`、`app.history.*`、`app.delete.*`、`app.composer.*`、`app.inspector.*`、`app.overview.*`、`app.citations.*`、`app.source.*`、`app.evidence.*`、`app.trace.*`、`app.task.*`、`app.answer.*`、`app.welcome.*`、`app.service.*`、`app.message.*`、`app.rail.*`、`app.copy.*`、`app.toast.*`），`settings.note.language` 文案改为「语言影响整个工作台的界面文案，回答语言跟随你的提问语言」。
- 静态文案：`index.html` 全面加标注 —— 标题、窗口 `aria-label`、三个菜单（含把标签包进 `<span>` 以免 `data-i18n` 覆盖快捷键）、窗口控制（`aria-label` + `title`）、左栏标题/工具提示/作用域/快捷问题、输入框 placeholder 与 aria、右栏标题/Tab/按钮、删除确认。`i18n.apply()` 新增 `data-i18n-title` 支持。
- 动态文案：`app.js` 里所有写死的中文改为 `tr()`（toast、历史空态/错误态/meta、徽章 `TASK_BADGES`/`ANSWER_BADGES` 改为 key + `taskBadgeLabel()`、证据卡片、artifact 元信息、Trace 各区块、刻度预览、欢迎页、服务异常页、复制提示、透明度状态）。
- 语言切换响应：新增 `relocalizeApp()`，在 `localechange` 时重建会话标题、历史列表、消息列表、右栏证据、Trace、输入区上下文标签；重建前记录 `scrollTop`、下一帧还原，避免切语种把对话滚到底。时间格式改用 `Intl.DateTimeFormat(currentLocale())`，消息时间改存 ISO 字符串在渲染时格式化，切语种后时间一并更新。
- 快捷提问：左栏按钮从 `data-prompt`（写死中文）改为 `data-prompt-key`，点击时用 `promptTextFor()` 取当前语种模板；欢迎页三个示例同样由字典生成。英文语种下发英文提问，模型侧本就按提问语言作答，因此不需要改后端提示词。
- 验证（8000 端口，headless Chrome）：切到 en-US 后左栏 `Workspace`、菜单 `Session/View/Help`、右栏 `Evidence inspector`、右栏面板 `This turn`/`Citations this turn`、输入框英文 placeholder 全部生效；切回 zh-CN 后为 `工作区`/`证据检查器`/`本轮概览`/`本轮引用`，历史 `11 条消息` 与四个快捷问题同步回中文，控制台 0 异常；`node --check app.js / i18n.js` 退出码 0。
- 资源版本：`i18n.js / app.js` 升至 `?v=20261215r52`（`styles.css` 本轮未改，保持 r51）。

### 10.28 设置页视觉重做（2026-12-15）

- 问题：原设置页是一块死黑底 + 扁平行 + 深色描边输入框，导航与内容几乎同色，内容列只占左上角，右下半屏全空。
- 材质分家：页面底色改成 `#0b0f11` 叠两处极淡天光径向（翡翠 7%、冷青 4.5%），仍是实底保证不透出工作台文字；左导航升级为 Z2 毛玻璃（渐变 + 复用 `.glass-grain` 噪点，噪点单独压到 3%）；选中项与保存按钮按 Z3 表镜处理。
- 导航：216 → 232 px，内距 `20/12/16`，导航项 34 → 40 px 高、圆角 10 px，选中态改为白 10% 渐变胶囊 + 1 px 内高光 + 8 px 柔和投影。
- 内容列：标题 18 → 22 px（`--text-emphasis`）；三块内容统一 `margin-inline: auto` 居中；分组卡片圆角 16 px、内距 20 px、角落柔光 + 单层淡边，去掉「卡片边框 + 输入框边框」的双层套娃 —— 输入框改用 `rgba(0,0,0,.24)` 底色 + 顶部 1 px 内阴影承托，focus 换成翡翠 42% 边 + 3 px 柔光。
- 操作条：从「顶部分隔线 + 贴底」改为浮起的玻璃条（12 px 圆角、内高光、投影），状态文字前加 6 px 翡翠状态点（错误态转危险色），保存按钮 34 px 高、渐变翡翠 + 45° `mask-composite` 亮棱，`:active` 原位缩到 0.985。
- 间距全部改用 `--sp-*` 令牌（4/8/12/16/20/24/32），过渡统一 180 ms。
- 验证（8000 端口，headless Chrome 2048×1152）：导航 232 px、面板 720 px、两者之间 32 px 无重叠；底部操作条高 60 px 贴内容列底部；三个标签页内容完整，控制台 0 异常。
- 资源版本：`styles.css / app.js / i18n.js` 升至 `?v=20261215r53`。
- 边界改渐变（2026-12-15 补）：设置页打开时给 `.app-window` 加 `settings-open`，标题栏底边 `border-bottom-color` 置透明，改由页面顶部 72 px 白色 4.5% → 透明的渐变承接；导航右缘去掉 `border-right`，改用 `background` 里 `right / 1px 100%` 的纵向渐变细线（14%–86% 区间可见、两端淡出）。资源版本再升至 `?v=20261215r54`。

### 10.29 设置页期间标题栏菜单按模态禁用（2026-12-15）

- 现象：设置页打开后点标题栏「会话 / 视图 / 帮助」没有反应。
- 根因：标题栏是独立层叠上下文（`z-index: 2` + `isolation: isolate`），`.menu-popover` 的 `z-index: 80` 只在标题栏内部生效；设置页在窗口层是 `z-index: 80`，整块盖在标题栏上下文之上，浮层展开后落在 `y≈91` 正好被设置页罩住（`elementFromPoint` 在浮层中心返回 `.settings-main`）。
- 方案（用户选定 B）：设置页按纯模态处理，打开时 `closeMenus()` + 给 `.menu-groups` 设 `inert`，并加 `.app-window.settings-open .menu-groups { opacity: .36; pointer-events: none; }` 做视觉退后；关闭时在淡出动画结束后恢复。窗口控制按钮（最小化/最大化/关闭）不在 `.menu-groups` 内，仍可点。
- 副作用：设置页期间「新建会话 / 显示隐藏栏 / 关于」不可用，需先返回应用。
- 快捷键同步挂起：`bindEvents` 的全局 `keydown` 首行加 `if (isSettingsOpen()) return;`，`Ctrl N / Ctrl L / Ctrl B / Ctrl Shift B` 在设置页期间全部失效，返回工作台后恢复；`Esc` 不受影响，仍由设置页自己的捕获监听关闭设置页。
- 资源版本：`app.js` 升至 `?v=20261215r56`（`styles.css` 保持 r55）。

### 10.30 语种选择器改自绘下拉（2026-12-15）

- 问题：原生 `<select>` 展开后由 Chromium/Windows 绘制选项列表（灰白底、黑字、直角），与暗色界面冲突，且 `option` 的圆角、内距、悬停态无法样式化。
- 结构：`<select id="settingsLocale">` 换成 `.settings-select`（触发器按钮 + `#settingsLocalePanel` 浮层 + 两个 `role="option"` 条目），保留 `settingsLocale` 这个 id 以免其他代码失联；语言名直接用各自母语（简体中文 / English），不进词典。
- 样式：触发器复用输入框规格（36 px、10 px 圆角、`rgba(0,0,0,.24)` 底 + 内阴影），展开态转翡翠描边 + 3 px 柔光、箭头 180° 翻转；浮层是 Z2 毛玻璃（`rgba(20,26,28,.86)` + `blur(28px) saturate(150%)`、12 px 圆角、1 px 亮边、`settings-select-in` 160 ms 自上淡入），选中项右侧显示翡翠对勾；`prefers-reduced-transparency` 与 `[data-reduce-transparency="true"]` 下回落 `#12181a` 实底。
- 交互（`setupLocaleSelect` / `setLocaleSelectOpen` / `syncLocaleSelect`）：点击开合、点击外部关闭、`↑/↓` 在选项间移动、`Enter/Space` 选中、`Esc` 只收起下拉（`settingsState.localeOpen` 为真时设置页的 Esc 监听直接放行，避免连设置页一起关掉）、`Tab` 关闭；选中立即 `i18n.setLocale()`，不做额外保存。
- 资源版本：`styles.css / app.js` 升至 `?v=20261215r57`。

### 10.31 设置页与标题栏交界处同色化（2026-12-15）

- 问题：标题栏（玻璃渐变叠窗口光场，合成约 `#1c2325`）、设置页顶部（白 4.5% 渐变 + 从 2% 处起的翡翠光斑，约 `#151b1d`）、左导航顶部（自带白 5% 渐变，又亮一档）三块颜色不同，去掉分隔线后交界处出现明显色阶，右上角光斑进一步放大这道坎。
- 做法：让三块在 `y=40` 处取同一个颜色 —— 设置态标题栏改为不透明 `#151b1d → #101618` 并关掉 `::before` 的 `backdrop-filter`；设置页顶部渐变起点设为同一个 `#101618`，180 px 内淡到 `#0b0f11`；翡翠光斑中心从 `76% 2%` 下移到 `74% 24%`；左导航底色渐变顶部改为全透明，140 px 后才加到白 3.2%。
- 代价：设置页期间标题栏不再呈玻璃质感，变成同一块哑光底；这是让接缝消失最稳的做法（不依赖取色去凑，不受窗口光场漂移影响）。
- 资源版本：`styles.css` 升至 `?v=20261215r58`。

### 10.32 移除导航底部配置文件路径（2026-12-15）

- 用户判断该行属于冗余信息，占据导航下半段留白但无实际用途。
- 删除范围：`index.html` 的 `<p class="settings-nav-foot" id="settingsEnvFile">`、`app.js` 的 `renderSettingsEnvFile()` 及其 4 处调用、`styles.css` 的 `.settings-nav-foot` 规则、`i18n.js` 的 `settings.envFile` 中英词条。
- 验证：headless 下 `#settingsEnvFile` 与 `.settings-nav-foot` 均为 null，导航子元素回到 2 个（返回按钮 + 分组），控制台 0 异常，语种下拉正常。
- 资源版本：`styles.css / app.js / i18n.js` 升至 `?v=20261215r59`。

### 10.33 移除窗口 GlowBorder 发光环（2026-12-15）

- 用户判断窗口四周那条绿色巡游光条多余，去掉后画面更干净。
- 删除范围：`index.html` 的 `<div class="glow-border">` 与 `glow-border.js` 引用、`app.js` `init()` 里的 `GlowBorder.mount()`、`styles.css` 的 `.glow-border` 规则与 `glow-border-pulse` 关键帧、`prefers-reduced-motion` 里的对应回落、`:root` 的 `--glow-1/2/3 / --glow-width / --glow-duration` 变量，以及 `glow-border.js` 本体。
- 窗口轮廓改由 `--shadow-window` 投影与底色对比交代，不再有描边或光条；`docs/ui-desktop/glow-border-demo.html` 作为历史演示页保留，不再被主应用引用。
- 验证：`document.querySelectorAll('.glow-border')` 为 0，控制台 0 异常，无 `glow-border.js` 请求，工作台各面板渲染正常。
- 资源版本：`styles.css / app.js` 升至 `?v=20261215r60`。

### 10.34 设置页改为模态浮层 + 行式设置（2026-12-15）

- 参照外部产品的设置范式重做形态：设置不再是整窗覆盖的工作区页面，改成窗口中央的模态面板（748×604、16 px 圆角、实底 `#121618` + 大投影），背后加 `.settings-scrim`（`rgba(3,5,6,.58)`、`z-index:70`）把工作台压暗，点击遮罩即可退出。
- 面板内部：左索引 232 → 176 px，去掉「← 返回应用」改成内容区右上角 X（`#settingsClose`）；内容由「卡片 + 竖排字段」改为「行」——`.settings-row` 左侧标题 + 说明、右侧控件右对齐（输入框 300 px、语种下拉 168 px），行间 1 px `rgba(255,255,255,.045)` 细线，分组标题降为 11.5 px 暗灰，卡片容器与双层边框全部去掉；底部操作条改为贯通面板、仅用 1 px 上边线与内容分隔。
- 主页面只做视觉语法统一：`.app-window` 三处天光强度下调（0.16 → 0.10、0.11 → 0.07、0.07 → 0.05），输入框边框 0.14 → 0.08、聚焦态 0.26 → 0.16；布局与功能未动。
- 已知取舍：遮罩盖住标题栏，因此设置面板打开期间窗口控制按钮（最小化/最大化/关闭）不可点，需先 `Esc` / X / 点遮罩退出；菜单区同时保持 `inert` 与快捷键挂起。
- 验证（headless Chrome）：面板 rect 748×604 居中，遮罩 `opacity:1`，每行两个子节点（左文案 + 右控件），X / 遮罩 / `Esc` 三种方式均可关闭且 180 ms 后 `hidden`，控制台 0 异常。
- 资源版本：`styles.css / app.js / i18n.js` 升至 `?v=20261215r61`。

### 10.35 语种选择改为保存后生效（2026-12-15）

- 原行为：选中语种立即 `i18n.setLocale()`，与同页其他字段「点保存才写盘」的心智不一致。
- 改法：`choose()` 只写 `settingsState.pendingLocale` 并标脏，`syncLocaleSelect()` 优先读草稿值，所以下拉显示待选语种而界面文案不变；`saveSettings()` 成功分支调用新增的 `applyPendingLocale()` 才真正切换并写 `localStorage`。保存失败（如 API Key 校验 400）不切换；关闭面板或重新 `loadSettings()` 时清空草稿，下拉回落到当前实际语种。
- 文案：`settings.desc.uiLanguage` 改为「选择后需点击保存才会切换」，`settings.note.language` 补「点击『保存』才会切换」。
- 验证：选 English 后 `document.lang` 仍为 `zh-CN`、下拉显示 English；点保存后变 `en-US`；选回中文但不保存就关闭，`lang` 保持 `en-US`；重开面板下拉与实际语种一致。
- 资源版本：`app.js / i18n.js` 升至 `?v=20261215r62`。

### 10.36 会话重命名（2026-12-15）

- 后端：`SessionRecord` 新增可空 `title` 列；`init_db()` 里加 `_ensure_session_title_column()`，SQLite 下用 `PRAGMA table_info` 检测缺列再 `ALTER TABLE … ADD COLUMN`，老库无需手工迁移。`_session_title(session, messages)` 优先返回自定义标题，为空才回落到首条用户消息。新增 `PATCH /sessions/{id}`（`SessionRenameRequest`：1–120 字符，strip 后为空返回 422，不存在返回 404），返回更新后的 `SessionSummary`。
- 前端：三点菜单第一项改为「重命名」，点后在该会话条目下方就地展开 `.session-rename`（圆角 10 px、白 4.5% 底、1 px 淡边），内含 `.session-rename-input`（32 px、深底内阴影、聚焦翡翠描边）与「取消 / 确认」（28 px、确认走翡翠主操作）；默认带入当前名称并全选，`Enter` 保存、`Esc` 取消。
- 保存成功后除了刷新历史列表，还要同步 `state.taskTitleText`——左栏「当前会话」标题缓存了这一份，只刷新列表会导致两处标题不一致（首次实现漏了这条，已修）。
- 验证：菜单三项顺序正确；输入框展开即聚焦全选；`Enter` 后 PATCH 200、历史行与「当前会话」标题同时更新、toast 提示、控制台 0 异常；刷新后标题保留；`Esc` 不写库。`pytest` 162 passed，`ruff` 全绿。
- 资源版本：`styles.css / app.js / i18n.js` 升至 `?v=20261215r63`，`app.js` 修完标题同步后为 `r65`。

### 10.37 重命名输入框改多行自适应（2026-12-15）

- 问题：32 px 单行 `<input>` 遇到长会话名会横向滚动、右侧被裁，无法读到全名。
- 改法：换成 `<textarea rows="1">`，配 `autoGrowRenameInput()`（`scrollHeight + 2` 夹在 `32–68 px`）；CSS 上 `resize:none`、`overflow-y:auto`、`overflow-wrap:anywhere`、`white-space:pre-wrap`、`overscroll-behavior:contain`，滚动条（Firefox `scrollbar-color`、WebKit 4 px 细条）默认透明，`hover / focus` 才显形；`maxlength=120` 与后端校验一致。
- 键盘语义：`Enter` 保存、`Shift+Enter` 硬换行（自动折行不写入 `\n`）、`Esc` 取消；内容为空白时「确认」按钮 `disabled`，不再依赖提交后 422。
- 验证：tagName 为 TEXTAREA；空内容 32 px，长文本长到 68 px 后不再增高（`scrollHeight 84 > clientHeight 66`），`overflow-y:auto`；`Shift+Enter` 写入换行且不触发保存；`Esc` 取消不改名称。
- 资源版本：`styles.css / app.js` 升至 `?v=20261215r66`。

## 11. 一句话交接

> 继续把 BioInsight 打磨成一个专业、克制、可追溯的桌面科研工作台：中央回答负责讲清结论，右侧证据负责证明结论，Trace 负责解释过程，所有修改都不能破坏真实 API 和现有功能。