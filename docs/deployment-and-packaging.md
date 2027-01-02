# 部署与使用指南

本文档覆盖 BGSA 的本地源码开发运行、单机云服务器 Docker Compose 部署、Windows x64 客户端打包，以及面向客户与管理员的完整使用说明和连接、凭证、草稿与数据处理边界。

## 1. 本地源码运行（开发与本地验证）

### 1.1 前置环境

- **操作系统**：Windows 10 1809+ 或 Windows 11 x64（运行桌面工作台）；服务端与管理台亦可在 Linux x64 运行。
- **Python 工具链**：CPython 3.13 与 `uv`。项目锁定 `PySide6==6.9.3` 与 `FluentQt==1.14.3`（[`calvinhxx/Fluent-Qt`](https://github.com/calvinhxx/Fluent-Qt)，导入名 `fluentqt`）。
- **Node.js 工具链**：Node.js 22+ 与 npm（仅用于本地调试或构建 `admin-web`）。

### 1.2 启动服务端（FastAPI）

```powershell
Copy-Item .env.example .env
# 编辑 .env，填写 DEEPSEEK_API_KEY 与首次启动用的 BGSA_ADMIN_INITIAL_PASSWORD
uv sync --extra test
uv run uvicorn bgsa.server.app:app --host 127.0.0.1 --port 8000
```

环境变量与数据库说明：
- 服务启动时自动加载根目录 `.env`，已存在于当前进程环境的同名变量优先。`.env` 已被 Git 忽略，严禁将真实 API 密钥或管理员密码写入 `.env.example` 或提交至仓库。
- 开发环境默认使用当前工作目录下的 SQLite 文件 `bgsa.db`；设置 `BGSA_DATABASE_URL` 可切换至 PostgreSQL（例如 `postgresql+psycopg://user:password@localhost/bgsa`）。
- 管理员引导账号仅在数据库首次创建管理员记录时读取 `BGSA_ADMIN_USERNAME`（默认 `admin`）与 `BGSA_ADMIN_INITIAL_PASSWORD`，后续修改该环境变量不会重置既有密码。
- `BGSA_TRIAL_MODE` 默认为 `true`（每个新访问主体免密钥创建 1 个配置项目）；设为 `false` 后，新建项目必须使用有效客户访问密钥和可用项目额度。

### 1.3 启动 Windows 桌面工作台（源码方式）

在另一终端中运行（开发环境默认连接 `http://127.0.0.1:8000`，亦可通过 `BGSA_SERVICE_URL` 环境变量指定本地地址）：

```powershell
uv run bgsa-workbench
```

### 1.4 启动管理控制台（可选开发模式）

若已执行 `npm run build` 生成 `admin-web/dist`，FastAPI 会直接通过 `http://127.0.0.1:8000/` 挂载管理控制台页面。如需前端热重载开发模式：

```powershell
Set-Location admin-web
npm ci
npm run dev
```

开发模式默认监听 `http://localhost:5173`，Vite 会自动将管理接口代理至本地 FastAPI 服务。

---

## 2. 云端单机 Docker Compose 部署

### 2.1 服务器要求

- Linux x64 云服务器、Docker Engine 与 Docker Compose v2.24 及以上版本。
- 将服务子域名 A 记录指向该服务器 IPv4 地址，并放行公网 TCP 80、TCP 443 与 UDP 443 端口。
- Caddy 自动申请并续期 HTTPS 证书，并将流量反向代理至容器内 `api:8000`。PostgreSQL 16 与 FastAPI 仅运行于 Compose 私有网络，不向公网暴露端口。

### 2.2 配置与启动

在服务器检出目标版本后创建并编辑 `.env`：

```sh
cp .env.example .env
```

在 `.env` 中填入：
- `BGSA_DOMAIN`：公开 HTTPS 域名（不含协议与路径）。
- `POSTGRES_PASSWORD`：PostgreSQL 密码，建议使用十六进制随机值（如 `openssl rand -hex 32`）。
- `BGSA_TRIAL_MODE`：受控测试或生产环境可设为 `false`，仅允许获授权用户建项。
- `BGSA_ADMIN_USERNAME` 与 `BGSA_ADMIN_INITIAL_PASSWORD`：管理员初始凭据。
- `DEEPSEEK_API_KEY`：DeepSeek 官方接口密钥（仅留存于服务端 `.env`，不进入 Git、Docker 构建上下文或客户端包）。

首次部署与版本升级均执行：

```sh
docker compose config --quiet
docker compose up --build -d
docker compose ps
```

### 2.3 部署核验与运维边界

- **管理控制台入口**：`https://<BGSA_DOMAIN>`（由 `Dockerfile` 多阶段构建并内置于 `api` 镜像的 `admin-web/dist`）。
- **版本检查接口**：`https://<BGSA_DOMAIN>/version` 应返回 `HTTP 200` 及当前 `api_version` 与兼容范围。
- **日志查看**：`docker compose logs --tail=100 api proxy db`。
- **数据卷与备份边界**：PostgreSQL 数据持久化于 `postgres-data` 卷，Caddy 证书持久化于 `caddy-data` 卷。`docker compose down -v` 会永久删除数据库卷，不应作为日常停止命令。若运维侧配置了数据库备份，须注意服务端每日自动清理 7 天前的在线 `admin_diagnostics` 记录并不会立即从既有历史备份文件中抹除数据，备份轮换周期应与合规保留要求一致。关于短期可丢弃生产测试环境的取舍见 [ADR 0001](adr/0001-short-lived-production-deployment.md)。

---

## 3. Windows x64 客户端打包发布

### 3.1 构建要求与命令

构建机需具备 Windows x64、CPython 3.13、`uv` 与可访问 PyPI 的网络。构建时通过 `BGSA_SERVICE_URL` 注入固定 HTTPS 服务源地址（不含路径、查询参数或凭据）；构建脚本不读取 `.env`，也不会将服务端密钥打入客户端：

```powershell
uv sync --extra build
$env:BGSA_SERVICE_URL = "https://<部署域名>"
uv run python scripts/build_windows_client.py
Remove-Item Env:BGSA_SERVICE_URL
```

### 3.2 产物校验与兼容范围

- 构建脚本读取 `pyproject.toml` 中的版本号，输出 `dist/BGSA-Workbench-v<版本>-windows-x64.zip` 与对应的 one-folder 目录。
- 脚本自动校验运行环境（Windows x64 + CPython 3.13）、`BGSA.exe`、`bgsa-service-config.json`、Shiboken6 原生扩展、Qt Windows 平台插件（`qwindows.dll`）及禁止出现的敏感文件（`.env`、`bgsa.db`、`credentials.json`、私钥文件），并执行 `BGSA.exe --smoke-test` 验证 Qt/Fluent-Qt 启动。发布包不含安装程序与自动更新器。
- 当前打包与 Qt/Fluent-Qt 烟测在 CPython 3.13 的 Windows 11 x64 环境完成实测；Windows 10 尚未开展独立实机启动验证。依据 [Qt for Python Windows 支持矩阵](https://doc.qt.io/qtforpython-6/overviews/qtdoc-windows.html) 与 [PyInstaller 平台说明](https://github.com/pyinstaller/pyinstaller/blob/develop/README.rst)，Qt 6.9 支持 Windows 10 1809+ 与 Windows 11 x64，运行环境同时需要 Microsoft Visual C++ 运行时。

---

## 4. 客户使用指南（桌面工作台）

### 4.1 下载与启动

1. 从本仓库 **GitHub Releases** 页面下载最新 Windows x64 客户端压缩包（`BGSA-Workbench-v<版本>-windows-x64.zip`），解压至本地目录。
2. 双击运行 `BGSA.exe` 启动双核对照工作台。窗口标题与底部状态栏会显示当前版本号、固定连接的服务端地址及连接状态徽标。
3. **首次建立会话**：
   - 若服务端开启一次性试用模式，首次启动弹窗输入展示昵称即可创建访问主体并获得 1 个免费配置项目额度。
   - 若服务端关闭试用模式（或需使用管理员分配的额度），首次启动仍需先输入展示昵称。进入主界面后点击右上角显示昵称的按钮，在「访问主体管理」中选择「客户访问密钥」，在密码框中输入管理员发放的密钥，点击「确认切换」即可加载对应项目列表。

### 4.2 核心操作流程

1. **新建与切换配置项目**：点击工具栏「新建」创建项目；点击「项目信息」展开抽屉可编辑项目名称与需求摘要并保存；通过下拉框在已有项目间切换。
2. **AI 配置对话（左侧主区）**：
   - 首次发送前，阅读并勾选数据处理与隐私说明复选框，确认后提示条自动折叠。
   - 用自然语言描述生产套数、配件清单、修改需求或成本优化诉求。遇到缺失阻塞规格或数量口径歧义时，AI 会先发起澄清；遇到推断阻塞字段时，需明确回复“确认”或“取消候选操作”。
   - 所有已提交变更实时联动同步至右侧 BOM 与项目版本号；UI 不展示模型内部思考。
3. **BOM 与规格编辑（右侧「BOM 与规格」标签）**：
   - 顶部横幅实时展示当前项目版本、配置完整度进度条、生产套数输入与当前报价摘要。
   - 可在表格中选中任意配件，通过下方结构化规格编辑器（或展开「高级规格 JSON」）手动增删改六类标准配件与目录外“其他配件”、记录未计价自定义属性、录入客户提供单价或勾选排除目录外配件。
4. **三档方案比较（右侧「三档方案」标签）**：
   - 在下方「硬性约束」表中勾选需要锁定的规格字段（左侧对话区顶部同步固定显示当前硬性约束条）。
   - 可选填写整批预算金额（元），点击「生成三档对比」查看经济型、标准型、精品型方案的总价、单套价、相对标准差额及逐项规格改动理由；确认后点击「应用所选方案」原子提交新配置版本与报价版本（超预算须先勾选「确认超预算应用」）。
5. **报价预览与历史（右侧「报价明细与历史」标签）**：
   - 点击「预览报价」调用确定性引擎实时测算（不写入历史）；确认无误后点击「保存本次报价」持久化并更新当前报价。
   - 报价明细表完整展示总数量、基础/折后单价、规格系数、边际阶梯依据、一次性开机费、条目金额与明示报价假设；历史报价列表完整保留历次已保存版本。
6. **配置变更追溯与撤销（右侧「配置变更记录」标签）**：
   - 查看每次版本递增对应的字段前后值记录，选中目标版本点击「撤销所选变更」可提交新的反向补偿版本。

---

## 5. 管理员使用指南（Web 管理控制台）

管理员通过管理后台网址及账号密码登录控制台（管理控制台与客户 API 共用同一 HTTPS 域名，但采用独立管理员会话认证）：

1. **登录与首登强制改密**：首次使用初始密码登录后，系统强制跳转至修改密码页面（新密码至少 12 位且不能与初始密码相同）；完成改密后方可访问控制台全部功能。
2. **访问授权与额度管理（「访问授权」区）**：
   - 可实时切换全局「一次性试用模式」开关。
   - 针对每个访问主体调整项目额度、发放或重新发放客户访问密钥、暂停/恢复/撤销密钥，或封禁/解除封禁主体。
   - **密钥明文一次性展示**：发放或轮换密钥后弹窗仅显示一次明文，关闭后即从页面内存清除，不可再次查看。
3. **脱敏配置项目与 AI 诊断（「配置项目」与「AI 诊断」区）**：
   - 仅展示访问主体编号、项目编号、更新时间、报价状态/金额/规则版本，以及 7 天内 AI 运行白名单诊断（操作/步骤 ID、模型、工具名、轮次、状态、版本、耗时、标准错误码）。
   - 如需受控清理测试数据，可按单个项目或单个访问主体执行级联删除。
4. **报价规则版本管理（「报价规则」区）**：
   - 编辑规则 JSON 并点击「保存草稿」（不影响在线客户报价）；点击「预览示例差异」核对新旧金额差额后，方可点击「发布新版本」生成不可变规则版本（`simulated-vN`）。
   - 历史版本表中支持点击「发布此版本内容作为新版本」执行无损回退。

---

## 6. 连接、凭证、草稿与数据处理边界

| 边界维度 | 当前系统行为与保障机制 |
| --- | --- |
| **服务连接与版本兼容** | 打包后的客户端固定连接构建时注入的 HTTPS 地址，不提供用户编辑或多服务切换。每次启动访问 `GET /version`，且每个写请求均携带 `X-Client-API-Version`；若服务端返回 `426 client_api_incompatible`，客户端立即阻止所有写操作、保留本机草稿并提示升级。连接状态明确区分断网（`network_unavailable`）、超时（`request_timeout`）与服务不可用（`service_unavailable`）。 |
| **凭证存储边界** | 访问主体会话凭证经 Windows 当前登录用户范围的 DPAPI 加密存于 `%LOCALAPPDATA%\BGSA\subject.dpapi`。客户访问密钥仅在兑换会话时短暂传入接口，不在客户端保存。DeepSeek API 密钥仅存于服务端环境变量。 |
| **本机保存受限** | 如果 Windows 拒绝写入会话或本地状态，客户端弹窗并在底部持续显示「本机保存受限」。仍可读取的旧草稿会按主体加载，无法写入的修改仅保留到退出。关闭前请保留未提交内容，并确认待查操作结果。若程序所在目录带有低完整性标记，从桌面双击同一文件也可能受限。请将可信发布包完整解压到普通用户目录，正常启动并验证草稿能跨重启恢复。保留原数据目录，无需改动 ACL 或使用管理员权限。 |
| **本机草稿与离线缓存** | 未发送聊天文本、未提交表单编辑及只读缓存按访问主体 ID 哈希隔离，经 Windows DPAPI 加密存于 `%LOCALAPPDATA%\BGSA\local-state\<hash>.dpapi`。离线时界面弹出警告条并标注“离线缓存”，禁止离线数据冒充服务端权威真相，同时禁止写入。切换主体前提示保留加密草稿、丢弃草稿或取消；切换后先清空旧主体界面与内存状态。 |
| **未知写入结果恢复** | 写操作在发出前即加密记录操作 ID、步骤 ID、目标项目与请求载荷；网络超时或中断时不自动重放。重启后或点击工具栏「待确认」按钮时，客户端先向 `GET /operations/{operation_id}` 查询服务端回执：若服务端已提交则直接同步状态并清除本地待查项；若尚无回执，则由客户显式选择复用原标识重试或丢弃。 |
| **版本冲突保护** | 当提交的 `expected_version` 落后于服务端版本时，服务端返回当前版本、当前值与冲突字段，客户端弹窗由客户选择「采用服务端版本」「合并并重试 / 重新应用」或「稍后处理」，杜绝静默覆盖。 |
| **数据处理与隐私边界** | 客户项目、对话历史、BOM、变更记录与报价保存在服务端数据库供恢复；发起 AI 对话时仅将当前消息、当前 BOM 与最近 12 条对话历史发送至 DeepSeek 官方接口（第三方数据留存以提供方政策为准）。管理员默认不可读取或导出客户对话原文、项目自由文本、提示词、工具参数或模型原文；无批量导出入口。 |
