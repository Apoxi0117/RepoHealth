# macOS 试用版验收

## 优先检查 Finder 联网

1. 将试用包解压。在 Mac 上运行 `Build-RepoHealth-Mac.command`，再用 Finder 打开生成的 `dist-mac/RepoHealth.app`。本轮验收建议使用带 Tk 的 Python 3.13 构建，与发布流程一致。应用里仍可以选择 Python 3.9.6 作为被检查环境。[Python 的 macOS 安装包](https://www.python.org/downloads/macos/)
2. 输入 [Whisper 仓库链接](https://github.com/openai/whisper)。确认空输入时「检查」禁用，粘贴后可点击，检查中按钮显示「检查中…」并暂时禁用。再用回车复查同一链接。
3. 成功时应显示 Whisper 的项目报告和实际检查的 Python 路径及来源。若报告认为当前环境缺依赖，可以直接点「切换 Python 环境」。FFmpeg 缺失时可展开查看实际查找过的目录。
4. 联网失败时应显示发生故障的域名、读取阶段和异常类型。点「复制诊断」可分享这些信息，点「改用本地文件夹」可选已有的项目资料继续检查。完成或失败后，检查按钮应恢复可用。

应用会用两个域名获取项目资料。先在 `github.com` 读取默认提交，再从 `raw.githubusercontent.com` 获取说明和清单。安装包使用 macOS 系统证书信任库进行 TLS 验证，并保留 Python 标准库的 HTTP 代理发现和显式 CA 环境设置。诊断仅展示已知目标域名、阶段、错误类别和异常类型。遵照系统信任仍可能遇到企业网络限制或代理配置差异，请保留 Finder 实测结果。[系统证书库实现](https://truststore.readthedocs.io/en/latest/)

有系统拦截提示时，优先测试已公证构建。对于自己刚从可信源码构建的测试包，可参照 Apple 的单个应用处理流程。[Apple 安全打开应用说明](https://support.apple.com/en-us/102445)

## 发布验收与 Apple 公证

发布流程会在 macOS runner 打包、重新解压最终 ZIP，在解压的应用内执行 GitHub 联网检查，并用 LaunchServices 启动该应用。这两步分别验证打包后的网络路径和图形进程启动。目标 Mac 上从 Finder 粘贴与点击，以及带下载隔离标记的首次启动，仍需用上述步骤验收。

可以在 GitHub Actions 仓库变量中将 `REPOHEALTH_MAC_NOTARIZE` 设为 `true`，并将 `REPOHEALTH_MAC_SIGNING_IDENTITY` 设为 Developer ID Application 证书的完整身份名称。需要在 GitHub Secrets 中配置下列凭证。

| Secret | 内容 |
| --- | --- |
| `REPOHEALTH_MAC_CERTIFICATE_BASE64` | 含 Developer ID Application 私钥的 Base64 编码 PKCS#12 |
| `REPOHEALTH_MAC_CERTIFICATE_PASSWORD` | PKCS#12 密码 |
| `REPOHEALTH_APPLE_ID` | 用于公证的 Apple 账号 |
| `REPOHEALTH_APPLE_TEAM_ID` | Apple Developer Team ID |
| `REPOHEALTH_APPLE_APP_PASSWORD` | 公证用 App 专用密码 |

启用后，流程会验证 Developer ID 签名，提交公证，将票据附加到应用并验证，再把应用压入发布 ZIP。公证失败时构建停止。凭证通过仓库 Secrets 配置。[Apple 公证说明](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution)
