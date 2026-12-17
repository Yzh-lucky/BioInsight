## 本次更新（v0.2.1）

- 证据检查器里的「导出 Markdown / 导出 BibTeX」两个按钮改为等宽居中排列，与上方标签栏留出间距

## 本次更新（v0.2.0）

- 中文主题会被改写成可命中的英文 PubMed 检索式，不再直接丢中文词去检索
- 检索为空时自动放宽一次检索式，仍然为空才报告无结果
- 支持「再来 10 篇」继续翻页，结果带综述 / 随机对照试验等证据类型标签
- 新增 PMC 开放全文段落读取，方法和样本量类问题不再只能靠摘要
- 支持从 PMID 里解析基因并直接取序列，不用自己抄基因名
- NCBI 请求共享缓存与全局限流，重复查询不再重复下载，并发更稳
- 证据面板支持导出 Markdown 与 BibTeX
- 失败提示按原因区分：余额不足、限流、超时、无结果各有对应建议
- 修复换新话题时仍沿用上一轮 PMID、导致整轮检索被跳过的问题
- 帮助菜单新增「使用案例」页，覆盖九个典型场景与等价问法

## 下载

- Windows 10/11（x64）：`BioInsight-Setup-<版本>-x64.exe`
- macOS：`BioInsight-<版本>-<arch>.dmg`（Apple Silicon 为 `arm64`）

Intel Mac 暂无预构建包，可按 README 的「本地构建」自行打包。

## 安装说明

安装包未做代码签名（个人项目，跳过了证书费用），系统会给出安全提示：

- Windows：SmartScreen 提示「未知发布者」，点「更多信息」→「仍要运行」。
- macOS：提示「已损坏，无法打开」，在终端执行
  `xattr -cr /Applications/BioInsight.app` 后再打开；或在
  「系统设置 → 隐私与安全性」中点击「仍要打开」。

## 首次启动

应用会打开设置页，需要填写：

- LLM 接口地址、模型名称、模型 API Key（兼容 OpenAI 协议，例如 DeepSeek）
- NCBI 联系邮箱（E-utilities 要求），NCBI API Key 可选

配置只保存在本机用户目录，不会上传。模型调用费用由你自己的 API Key 承担。

## 数据位置

- Windows：`%APPDATA%\BioInsight\`
- macOS：`~/Library/Application Support/BioInsight/`

卸载后该目录仍会保留，需要彻底清理时手动删除。
