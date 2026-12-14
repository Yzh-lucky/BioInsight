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
