# AGENTS.md — clash-ip-purity

> 给所有 AI 的最小交接卡。改动前先读本文件。

## 是什么
Clash Party（mihomo）的本地伴侣工具：检测当前出口 / 逐节点检测出口 IP 的纯净度与风险，并把评分徽标注入 Clash Party 节点卡片。
检测源：Ping0（ping0.cc，HTML 解析）、IPPure（https://my.123169.xyz/v1/info）、ipwho.is（地理位置兜底）。

## 运行
- 生产：`./install.sh` → systemd --user 单元 `clash-purity.target`（总开关）+ `clash-purity.service`（8787）+ `clash-purity-bridge.service`（CDP 9222）。
  两个 service 随 target 自启、`Restart=always`、桥 `PartOf` 后端；`loginctl enable-linger` 时开机即起。
  启停用 `systemctl --user {start,stop,restart,status} clash-purity.target`。
- 开发/调试：`./start.sh`（前台）或 `PYTHON=python3 ./start.sh`；`./uninstall.sh` 卸载服务。
- 依赖：系统 `python3`（3.9+）标准库；**不允许引入 pip / npm 依赖**。
- 外部依赖：运行中的 Clash Party 内核（自动发现 `/tmp/mihomo-party-<uid>-*.sock`，也支持 `CLASH_CTL=http://127.0.0.1:9090 CLASH_SECRET=xxx`）。

## 文件
- `server.py`：后端（内核控制、检测、任务调度、HTTP API、静态文件服务）
- `static/index.html|style.css|app.js`：前端（无构建、无依赖）
- `static/inject.js`：注入 Clash Party 渲染进程的节点卡片徽标脚本（`window.__clashPurity.apply`）
- `purity_bridge.py`：CDP 注入桥（连 `127.0.0.1:9222`，推 `/api/results` 给页面；单实例文件锁 `/tmp/clash-purity-bridge.lock`）
- `systemd/*.service`：unit 模板（`@APP_DIR@`、`@PYTHON@` 由 `install.sh` 填充）
- `install.sh` / `uninstall.sh` / `install-launcher.sh`：安装、卸载、改写 Clash Party 启动入口（备份到 `backup/`）
- `launch-clash-party.sh`：Clash Party 启动包装（优先 `systemctl --user start` 两个服务，未装服务时 nohup 兜底；`exec mihomo-party --remote-debugging-port=9222`）
- `data/results.json`：检测结果持久化（原子写入）；`data/server.log`、`data/bridge.log`：运行日志
- `start.sh`：前台启动（调试）；`backup/`：启动器原文件与历史备份（gitignored）

## 界面数字 / 注入

- 徽标挂在延迟按钮内部 `div.flex.items-center.justify-end` 的首个 `span.cp-purity-badge` 上，
  数据是 `/api/results` 的精简副本（`compositePurity/ping0/ippure/ip`）。
- 三个用户级启动入口指向 `launch-clash-party.sh`：`~/.config/autostart/mihomo-party.desktop`、
  `~/.local/share/applications/mihomo-party.desktop`、`~/Desktop/mihomo-party.desktop`。
- **未修改** `/opt/clash-party` 与 `~/.config/mihomo-party`；注入只在渲染进程 DOM 层。
- 改启动器或 UI 结构后，需完全退出并重启 Clash Party 才生效；桥会自动等待 9222 并补注刷新后的页面。
- 联动刷新：`inject.js` 在 document 捕获阶段监听点击：
  - 按钮 `title` 为 `测试/測試/Test`（分组延迟按钮）→ 向上找首个 `.flag-emoji` 的分组名 → `GET /api/refresh?group=<组名>`；
  - 节点卡片延迟按钮（含 `div.flex.items-center.justify-end`）→ 所在卡片唯一 `.flag-emoji` 的 title 为节点名 → `GET /api/refresh?node=<节点名>`。
  - 用 `new Image()` 发 GET 绕过页面 CSP（`default-src 'self'` 拦 fetch；`img-src *` 允许图片）。
  - 服务端 `request_refresh()` 入队 → `refresh_worker()` 串行执行（与 `op_lock`/`JOB` 共用），12 秒内已测节点跳过，取消时清空队列。
  - 前端升级/改版后若联动失效：确认按钮仍是 `button[title="测试"]`、节点延迟按钮仍含上述 div/flag 结构。
- 前端升级/改版后若徽标不显示：看 `data/bridge.log` 是否 `注入成功/已推送`，再重新确认 `.flag-emoji`、`button[title]`、`w-min` 等结构。

## 红线（务必遵守）

1. 任何切换节点/模式的路径，必须在 `finally` + `SIGTERM/SIGINT` + `atexit` 恢复 `mode` 与 `GLOBAL.now`（见 `snapshot()` / `restore()` / `pending_restore`）。
2. 同一时间只允许一个切换类操作（`op_lock`），批量检测中禁止并发切换。
3. 批量检测只处理 `is_concrete_node()` 为真的真实节点，过滤流量/到期信息伪节点与策略组。
4. 不改 Clash Party 安装目录 `~/.config/mihomo-party`、`/opt/clash-party`；只通过其控制套接字操作。
5. 修改前先备份：`cp data/results.json data/results.json.bak-$(date +%H%M%S)`（如存在）。
6. 不提交 `data/`、`backup/`、`__pycache__/`（见 `.gitignore`）。

## API 速查
- `GET /api/status` 内核信息 + 可检测代理组
- `GET /api/check` 检测当前出口；`GET /api/check?node=<名称>` 切节点检测后恢复
- `POST /api/scan {"group":"GLOBAL"}` 批量检测；`POST /api/scan/cancel` 取消；`GET /api/scan/status` 进度
- `GET /api/results` 历史结果（失败刷新会保留上次成功分数并记 `lastError`）
- `GET /api/refresh?group=<组名>` 或 `?node=<节点名>` 联动刷新（也支持 `POST /api/refresh {"group"|"node"|"nodes"}`），入队返回 `{ok,added,queued,label}`
- `GET /api/refresh` 无效节点返回 400；`POST /api/scan/cancel` 同时清空待刷新队列
