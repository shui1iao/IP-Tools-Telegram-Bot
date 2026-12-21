# Changelog

## [0.1.11] - 2026-12-21

- 修复 bgp.tools 搜索异常时只尝试 `/24` 和 `/23`、导致其他网段取不到 BGP 图的问题。现在先用 RIPEstat 查询目标公网 IPv4 的路由前缀，再向 bgp.tools 获取路径图。
- 主查询失败或路径图缺失时，尝试 bgp.tools 搜索返回的匹配前缀。超时和部分临时服务错误自动重试一次；遇到限流不连续重试。
- 分别提示前缀查询失败、暂无可见路径、上游限流、返回内容无效和图片转换失败，不再把所有情况都归因于临时故障。

## [0.1.10] - 2026-11-29

- 修复超长 BGP 图触发 Telegram `Photo_invalid_dimensions`：`bgp_fetch.py` 与 `svg_to_png.js` 在渲染前按 SVG 尺寸/viewBox 自动限制 `宽 + 高 ≤ 9600`，并移除 `svg_to_png.js` 的 1800px 高度硬裁剪避免纵图模糊。
- `bot.js` 发图统一增加尺寸与体积检查：超 `宽 + 高 > 10000` 或 `> 10MB` 自动临时等比缩放发送；极端细长图（宽高比 `> 20:1`）或 Telegram 仍拒收时自动降级 `replyWithDocument` 原图发送。
- `download_ippure.js` 补齐 `https://ipv6.icanhazip.com/` 拦截（防无 IPv6 出口宿主机卡住）及 `try/finally` 确保异常退出关闭 Chromium。

## [0.1.8] - 2026-08-28

- 修复 bgp.tools 返回登录页或其他 HTML 时被误当成 SVG 转换并回显堆栈的问题。
- 使用可识别的项目 User-Agent，移除无效的 `loggedin` 查询参数，并在转换前校验真实 SVG 内容。
- SVG 渲染器失败时自动尝试后续转换器，提高 BGP 图片生成的容错能力。
- 升级 sharp/libvips，修复上游已披露的高危图像处理漏洞。

## [0.1.7] - 2026-06-06

- 新增 `/ip` 文本查询命令，支持直接查询 IP/域名的地理位置、ISP、组织、AS、时区和代理/数据中心标记。
- 回复包含 IP/域名的消息后发送 `/ip` 可自动提取目标。
- IP/BGP 图片选择菜单新增“IP 信息”按钮。

## [0.1.6] - 2026-06-06

- 补齐上次发布后的版本号，确保本地源码、GitHub Release 和 Docker 镜像版本一致。

## [0.1.5] - 2026-05-20

- 补充 SECURITY 安全说明和 Issue 模板，并完善 Release 附件。

## [0.1.4] - 2026-05-20

- 加入基础 CI、防泄密检查、Actions Node24 兼容设置和本地项目健康检查。

## [0.1.3] - 2026-05-20

- 补齐中英双语 README、统一部署说明，并加入本地 release helper。

All notable changes to this project are documented here.

## [0.1.2] - 2026-05-19

- 修复 Release workflow YAML，确保 tag 发布会自动用 CHANGELOG 生成 Release notes。

## [0.1.1] - 2026-05-19

- 维护版本发布流程：新增 CHANGELOG 与 Release Drafter；Docker 发布保留 latest、版本号和 sha 标签。
