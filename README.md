<div align="center">

# Clash IP Purity

**在 Clash Party 节点卡片的延迟数字旁，直接显示出口 IP 的「纯净度」评分。**

不用逐个切节点、不用开网页查 IP —— 哪个节点干净，一眼看完。

[![Python](https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Dependencies](https://img.shields.io/badge/dependencies-0-2ea44f)](#)
[![systemd](https://img.shields.io/badge/systemd-user%20service-000000)](#-systemd-服务)
[![Clash Party](https://img.shields.io/badge/Clash%20Party-2.x-ff6b35)](#)
[![Last Commit](https://img.shields.io/github/last-commit/tao537/clash-ip-purity?label=last%20commit)](https://github.com/tao537/clash-ip-purity/commits/main)

<img src="docs/badges.png" alt="Clash Party 节点卡片上的纯净度徽标" width="860">

<sub>真实界面截图：每个节点延迟数字左侧的 <b>纯NN</b> 彩色徽标就是本工具注入的纯净度评分</sub>

</div>

---

## ✨ 它是什么

**Clash IP Purity** 是一个本地小工具，为 [Clash Party](https://github.com/mihomo-party-org/clash-party)（mihomo 内核）补上它没有的能力：**检测节点出口 IP 的纯净度**。

- Clash Party 自带的「网络信息」只内置 `ip.sb` / `ipwho.is` / `ipapi.is` 等基础字段，**不支持添加自定义 IP 纯净度 API**，也没有通用插件机制（它的「插件」指机场 `.cpx` 登录插件）。
- 本工具作为**外部伴侣**运行：读取 Clash 内核控制套接字，通过 Clash 代理访问 [Ping0](https://ping0.cc/) 与 IPPure 两家纯净度源，把综合评分以徽标形式显示到每个节点卡片上。
- **零第三方依赖**：只用系统 Python 3 标准库，不装 pip 包、不需要 Node 构建。

### 效果预览

<table>
<tr>
<td width="50%"><img src="docs/web-ui.png" alt="网页端：当前出口 + 批量检测"><br><sub>网页端：当前出口详情 + 45 个节点批量检测、排序</sub></td>
<td width="50%"><img src="docs/clash-party.png" alt="Clash Party 节点卡片"><br><sub>Clash Party 节点卡片：延迟数字左侧显示「纯NN」徽标</sub></td>
</tr>
</table>

## 🚀 功能特性

| | 功能 | 说明 |
|---|---|---|
| 🏷️ | **节点卡片徽标** | 在延迟数字左边显示 `纯88` 这类彩色小徽标；悬停可看 Ping0 风险、机房/住宅、原生/广播、共享人数、IPPure 纯净度等明细 |
| 🔄 | **联动刷新** | 点分组标题的「测试」按钮刷新延迟，该组节点自动排队重测纯净度；点单个节点的延迟按钮只重测该节点，徽标约 2 秒内更新 |
| 🧪 | **双源评分** | Ping0 风险值 + IPPure 欺诈分，综合纯净度 = `100 − 均值`（0–100，越高越干净） |
| 📦 | **批量检测** | 选代理组一键逐个切节点检测，结果落盘 `data/results.json`，支持排序、单节点重测、取消并自动恢复原模式/原节点 |
| 🌐 | **当前出口** | 直接走 Clash 混合端口查询当前出口，不切节点、不改模式 |
| ⚙️ | **systemd --user 托管** | 服务与注入桥由用户级 systemd 管理：开机（Linger）自启、崩溃自动重启、`PartOf` 联动停止 |
| 🪶 | **轻量无侵入** | 仅本地回环监听；只读内核控制接口，**不修改** Clash Party 安装文件与配置 |

## 🧠 工作原理

```mermaid
flowchart LR
  subgraph CP["Clash Party 渲染进程"]
    CARD["节点卡片 · 延迟数字 + 纯NN 徽标"]
    INJ["inject.js · 点击监听"]
  end
  subgraph SVC["systemd --user"]
    SRV["clash-purity.service · server.py :8787"]
    BR["clash-purity-bridge.service · purity_bridge.py"]
  end
  CORE[("mihomo 内核 · unix socket")]
  SRC[("Ping0 / IPPure / ipwho.is")]

  CARD -- "点击「测试」或节点延迟" --> INJ
  INJ -- "GET /api/refresh" --> SRV
  SRV -- "临时切 GLOBAL / 逐节点" --> CORE
  CORE -- "混合端口 7890" --> SRC
  BR -- "CDP 9222 注入并推送" --> CARD
  BR -- "GET /api/results" --> SRV
  SRV <--> DB[("data/results.json")]
```

1. `launch-clash-party.sh` 以 `--remote-debugging-port=9222` 启动 Clash Party（仅本机回环）。
2. `purity_bridge.py` 通过 CDP 把 `static/inject.js` 注入渲染进程，轮询本地 `/api/results` 并推送给页面，在节点卡片延迟按钮里渲染徽标。
3. `server.py` 负责内核控制、检测与调度：查询时走 Clash 混合端口，批量/联动检测时临时切 `GLOBAL` 模式逐节点切换，结束/取消/退出/信号时恢复原模式与原节点。
4. 点击 Clash Party 里的「测试」或节点延迟按钮时，`inject.js` 用 `new Image()` 发 GET 请求（绕过渲染页 CSP）触发对应组/节点的重测。

## 📦 快速开始

**环境要求**：Linux 桌面（X11/Wayland，systemd 用户会话）、Clash Party 2.x、Python 3.9+、`curl`。

```bash
git clone https://github.com/tao537/clash-ip-purity.git ~/clash-ip-purity
cd ~/clash-ip-purity

./install.sh            # 1) 注册并启动 systemd --user 服务（8787 后端 + CDP 注入桥）
./install-launcher.sh   # 2) 给 Clash Party 的桌面/菜单/自启入口挂上调试端口（自动备份原文件）
```

然后：

1. **完全退出 Clash Party**（右下角托盘图标右键 → 退出），再从桌面图标或应用菜单重新打开。
2. 打开 <http://127.0.0.1:8787>，选择代理组点「检测全部节点」做一次批量检测。
3. 回到 Clash Party，节点卡片延迟数字左侧就会出现彩色 `纯NN` 徽标。

> 只对你**检测过**的节点显示徽标。之后订阅新增节点时，到网页端点一次批量检测（或点分组「测试」）即可。
> 不想用 systemd 时，也可以 `./start.sh` 前台运行服务 + 手动运行 `./launch-clash-party.sh` 启动 Clash Party。

## 🏷️ 评分与徽标

**综合纯净度** = `round(100 − (Ping0 风险值 + IPPure 欺诈分) / 2)`，满分 100。

| 综合纯净度 | 档位 | 徽标颜色 |
|:---:|:---:|---|
| ≥ 80 | 极佳 | 🟢 绿 |
| ≥ 60 | 良好 | 🟢 黄绿 |
| ≥ 40 | 一般 | 🟡 黄 |
| ≥ 20 | 较差 | 🟠 橙 |
| < 20 | 极差 | 🔴 红 |

- 徽标示例：`纯88`、`纯45`、`纯10`；悬停 tooltip 展示 Ping0 风险值/风险标签、IP 类型（机房/住宅）、原生/广播、共享人数、IPPure 纯净度/欺诈分。
- 徽标就在延迟按钮内部，点击它仍会正常触发 Clash Party 自身的延迟测速，同时触发本节点的纯净度重测。

### 检测源

| 来源 | 取到的字段 | 接口 |
|---|---|---|
| **Ping0** | 风险值（0–100）、IP 类型（机房/家庭宽带）、原生/广播、共享人数 | `https://ping0.cc/`（HTML 解析，配合 `curl` 兜底 TLS） |
| **IPPure** | 纯净度、欺诈分、住宅/机房、原生/广播、ASN | `https://my.123169.xyz/v1/info` |
| **ipwho.is** | 地理位置、ASN 等基础信息兜底 | `https://ipwho.is/` |

检测请求经 Clash 混合端口（默认 `7890`）发出；若出口 IPv4 与 IPv6 不同，网页端会给出提示。

## 🔄 联动刷新细节

- 在 Clash Party 点击**分组标题的「测试」** → 该组全部节点加入重测队列；点击**单个节点卡片的延迟按钮** → 只重测该节点。
- 请求只入队，由后端**串行**执行（与批量检测共用锁，避免同时切换内核）；正在检测时再点会自动排队。
- **12 秒内**刚测过的节点跳过，防连点；失败时**保留上次成功分数**（结果中记录 `lastError`），不会把旧徽标抹掉。
- 网页端「取消」会同时清空待刷新队列。
- 重测期间临时进入全局模式并切换节点，结束后自动恢复原模式与节点；已实测恢复为 `mode=rule`、`GLOBAL.now=DIRECT`。

## 🛠️ systemd 服务

`./install.sh` 会把 `systemd/` 下的模板填充为当前目录路径，写入 `~/.config/systemd/user/` 并 `enable --now`：

| Unit | 作用 | 端口 |
|---|---|---|
| `clash-purity.target` | 总开关：`Wants` 下面两个服务，启停/重启它即可同时操作两者 | — |
| `clash-purity.service` | 后端：内核控制、检测、任务调度、HTTP API 与静态页面 | `127.0.0.1:8787` |
| `clash-purity-bridge.service` | CDP 注入桥：连 `127.0.0.1:9222`，注入 `inject.js` 并推送结果；`PartOf` 后端，随后端一起停 | — |

```bash
# 状态与日志
systemctl --user status clash-purity.target
tail -f data/server.log data/bridge.log

# 重启 / 停止 / 启动（target 会同时作用于后端与注入桥）
systemctl --user restart clash-purity.target
systemctl --user stop clash-purity.target
systemctl --user start clash-purity.target

# 卸载服务（data/ 与 backup/ 保留）
./uninstall.sh
```

- 开机常驻：`loginctl enable-linger $USER`（安装脚本会检测并提示；已开启则开机即自动运行，无需登录桌面）。
- 可用环境变量（写进 unit 或 `systemctl --user edit clash-purity.service`）：
  - `PURITY_PORT`（默认 `8787`）
  - `CLASH_CTL=http://127.0.0.1:9090` + `CLASH_SECRET=xxx`（非 Clash Party 内核时用 HTTP 控制器）
  - `PURITY_CLASH_DEBUG_PORT`（默认 `9222`）、`CLASH_PARTY_BIN`（默认 `/opt/clash-party/mihomo-party`）
- 若改过 `PURITY_PORT`，记得同步桥的 `PURITY_URL`（`systemctl --user edit clash-purity-bridge.service`）。

## ⚠️ 注意事项

- **批量检测会临时切换节点**：约 2–4 秒/节点，期间网络依次经过各节点，请避免重要操作或大流量下载；正常完成、取消、`Ctrl+C`、服务退出都会自动恢复原模式与原节点。**检测进行中请不要退出 Clash Party**（内核消失会导致恢复失败，重启后在 Clash Party 手动切回原模式/节点即可；结果里会记录 `restoreErrors`）。
- 检测源可能出现反爬/超时（如 Ping0 返回 Cloudflare 403）；重试或换个节点即可，工具会保留上次成功结果。
- 只监听 `127.0.0.1`，不对外暴露；只读 Clash Party 控制套接字，**不修改** `/opt/clash-party` 与 `~/.config/mihomo-party`。
- 徽标依赖 Clash Party 的 DOM 结构（`.flag-emoji`、延迟按钮结构）。应用大版本改版后若徽标不显示，先查 `data/bridge.log` 是否 `注入成功`；若选择了节点但无徽标，说明该节点尚未检测。
- 应用更新若重写了桌面/自启入口，重新执行 `./install-launcher.sh` 即可恢复（原始文件已备份在 `backup/`）。

## ❓ FAQ

**为什么不在 Clash Party 里直接添加检测源？**
它「网络信息」卡的「添加」只接受网络延迟自定义 URL，不是纯净度 API；内部 IP 数据源是写死的。其插件体系是机场 `.cpx` 订阅登录，也不是通用扩展。因此采用外挂注入方案。

**为什么重启 Clash Party 后服务还在、徽标也在？**
后端与注入桥由 `systemd --user` 托管，独立于 Clash Party 生命周期：Clash Party 关闭时桥会待机轮询 `9222`，重新带调试端口启动后自动重连、补注并推送结果，无需任何操作。

**徽标没出现怎么排查？**
```bash
ss -tln | grep -E ':(8787|9222)'                # 两个端口都应在监听
tail -n 20 data/bridge.log                      # 应看到 已连接页面 / inject.js 注入成功 / 已推送 N 个节点
curl -s http://127.0.0.1:8787/api/status | head -c 200
```
确认 Clash Party 是通过 `launch-clash-party.sh`（或改好的桌面入口）启动的，且该节点在 8787 页面里检测过。

**会把我的节点信息上传到哪吗？**
不会上传到任何自建服务器。检测时只向 Ping0 / IPPure / ipwho.is 发起与你访问网页等价的查询请求；结果只保存在本地 `data/results.json`。

## 📁 项目结构

```text
clash-ip-purity/
├── server.py                     # 后端：内核控制 / 检测 / 批量与联动调度 / HTTP API
├── purity_bridge.py              # CDP 注入桥：注入 inject.js 并推送 /api/results
├── static/
│   ├── index.html · style.css · app.js   # 网页端（当前出口 + 批量检测，无构建）
│   └── inject.js                 # 注入 Clash Party 的徽标渲染与点击监听
├── systemd/
│   ├── clash-purity.service      # systemd --user 单元模板
│   └── clash-purity-bridge.service
├── install.sh                    # 安装并启动 systemd --user 服务
├── install-launcher.sh           # 改写桌面/菜单/自启入口（自动备份）
├── uninstall.sh                  # 卸载服务
├── launch-clash-party.sh         # Clash Party 启动包装（带 9222 调试端口）
├── start.sh                      # 前台启动（开发调试用）
├── docs/                         # 截图
├── data/                         # 运行数据与日志（gitignored）
└── backup/                       # 启动器原文件备份（gitignored）
```

## API 速查

| 接口 | 说明 |
|---|---|
| `GET /api/status` | 内核连接状态、模式、可检测代理组 |
| `GET /api/check` / `?node=<名称>` | 检测当前出口 / 切到指定节点检测后恢复 |
| `POST /api/scan {"group":"GLOBAL"}` | 批量检测；`POST /api/scan/cancel` 取消；`GET /api/scan/status` 进度 |
| `GET /api/results` | 历史结果（失败刷新保留上次成功分数并记 `lastError`） |
| `GET /api/refresh?group=<组名>` / `?node=<节点名>` | 联动刷新入队（也支持 `POST {"group"\|"node"\|"nodes"}`） |

## 声明

- 本项目为非官方社区工具，与 Clash Party / mihomo 项目无关联。
- 纯净度评分来自第三方站点，仅供参考，不构成任何网络质量或安全承诺。
- 请遵守所在地区法律法规及服务商条款，仅用于自有网络环境的质量自检。
