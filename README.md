# OpenAppFilter Build

使用 GitHub Actions 将 OpenAppFilter **7.0.2** 编译为适配下列系统的 APK：

- ImmortalWrt 25.12.2，r38135-0c4cd0f9920a
- x86/64，GCC 14.3.0，musl
- Linux 6.12.103
- 内核 ABI：`0413601b1c3f0490e17f340fe09229ea`

官方 SDK、源码提交和 feeds 提交均已锁定。构建会检查内核包依赖、模块 vermagic 和架构；任何不匹配均使构建失败，不输出“已验证”安装包。不修改 vermagic，不强制安装，不刷写固件。

## 运行

在仓库 **Actions → Build OpenAppFilter for ImmortalWrt 25.12.2 → Run workflow** 手动触发，或向 main 推送工作流/脚本。完成后下载该次运行的 `OpenAppFilter-7.0.2-ImmortalWrt-25.12.2-x86_64` artifact。失败时下载 `build-diagnostics` 检查日志。

仓库不需要保存路由器密码、SSH 密钥、VPN 密钥、订阅、Cloudflare 凭据或用户购买的特征库。工作流仅下载官方公开源码与构建资源。

## 安装前

构建成功不等同于路由器实测通过。先备份现有规则和上传的特征库。7.x 使用新的配置、规则和特征库布局，旧版 6.x 配置不能直接覆盖新版配置。应先核查迁移与包冲突，再安装和测试；本仓库没有自动部署功能。

源码：https://github.com/destan19/OpenAppFilter/tree/v7.0.2

SDK：https://downloads.immortalwrt.org/releases/25.12.2/targets/x86/64/
