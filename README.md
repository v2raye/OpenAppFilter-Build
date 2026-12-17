# OpenAppFilter Build

长期使用 GitHub Actions 监控 **ImmortalWrt 最新正式版** 和 **OpenAppFilter 最新正式版**，为 **x86/64** 自动构建匹配的 APK。

## 自动行为

- 每天北京时间 05:00 检查一次；也可在 Actions 中手动运行。代码提交不会自动触发构建。
- 从 ImmortalWrt 官方下载站选取最高正式版本，忽略 SNAPSHOT、RC 和测试版本。
- 定时检查默认跟踪 OAF 官方 GitHub 最新正式发布版；手动运行可在 `oaf_source` 中选择 `release`（默认）或 `master`（上游 `master` 分支最新提交），均锁定此次检查得到的源码提交。
- 手动选择 `master` 构建的包会以 **Pre-release** 形式发布，不覆盖正式版的 `Latest` 标记；正式版发布后仍会独立构建。
- SDK 与 feeds 随固件版本自动选择，校验 SDK 和构建元数据 SHA-256。
- 固件版本、OAF 源码提交或 SDK 哈希任一改变，且该组合尚未成功发布时才构建。
- 已有完整成功 Release 则直接结束，不安装编译依赖、不重新编译。
- 构建或上传失败不会标记为完成，下次检查复用同一草稿重试；多个遗留草稿需先人工清理。
- 已正式发布但附件不完整时，在版本检查阶段直接报错，不重新编译或覆盖。
- 手动任务与定时任务共用发布并发组，正在运行的任务不会被新任务取消。
- 架构、vermagic 或内核 ABI 不匹配则失败，不修改 ABI、不强制安装。
- 必须包含 appfilter、kmod-oaf、LuCI 界面和简体中文语言包，以及 APK 签名公钥 `public-key.pem`；签名验签通过后才发布。私钥不上传。
- 成功包发布到仓库 **Releases**，没有短期 artifact 保留限制。失败诊断单独保留 7 天。

北京时间每天 05:00（UTC 前一天 21:00）检查；实际执行可能受 GitHub 排队影响。首次运行构建当前最新组合，作为基线。

## 安装范围

仅编译插件，不编译固件、不自动升级路由器。每个 Release 标明对应固件和内核。为最新固件编译的包不能直接用于旧内核。

升级前备份规则和上传的特征库。7.x 使用新的配置和特征库布局，不能直接用 6.x 配置覆盖。构建通过仍需路由器实测。

仓库无需路由器密码、SSH/VPN 密钥、订阅、Cloudflare 凭据或购买的特征库。发布使用当前任务自动提供的 GitHub Token。

## 文件

- `.github/workflows/build.yml`：定时检查和构建。
- `check.py`：发现版本、校验元数据、判断已有成功包。
- `build.sh`：使用对应 SDK 编译并校验。
- `configure-feeds.py`：保留 SDK 锁定的 base feed，并配置对应正式版本的其他 feeds。
- `prepare.py`：排除 SDK 中旧 OAF 配方，保留原内核配置与 ABI。
- `publish.py`：先上传草稿 Release，全部成功后再正式发布。

上游：[OpenAppFilter](https://github.com/destan19/OpenAppFilter) · [ImmortalWrt](https://downloads.immortalwrt.org/releases/)
