# 云端部署与 Windows 客户端

## 云端部署

部署需要一台 Linux x64 云服务器、Docker Engine 与 Docker Compose v2.24 或更新版本。将域名 A 记录指向服务器，并允许公网访问 TCP 80、TCP 443 和 UDP 443。Caddy 会自动申请、续期 HTTPS 证书并把请求转发到 FastAPI。PostgreSQL 和 FastAPI 不直接发布公网端口。

在服务器上检出对应版本后配置服务端环境文件：

```sh
cp .env.example .env
```

编辑 `.env`，填写 `BGSA_DOMAIN`、`POSTGRES_PASSWORD`、`BGSA_ADMIN_INITIAL_PASSWORD` 和 `DEEPSEEK_API_KEY`。数据库密码建议使用十六进制随机值，例如 `openssl rand -hex 32`。DeepSeek key 只填入服务器的 `.env`。该文件不进入 Git、Docker 构建上下文或客户端包。

首次部署和升级使用同一命令：

```sh
docker compose config --quiet
docker compose up --build -d
docker compose ps
```

管理页面位于 `https://<BGSA_DOMAIN>`。API 版本检查端点为 `https://<BGSA_DOMAIN>/version`。SQLite 不用于云端部署，Compose 将 FastAPI 指向带持久卷的 PostgreSQL。服务端启动会创建当前版本所需的数据表。

检查最近服务日志可用 `docker compose logs --tail=100 api proxy db`。更新代码后再次执行 `docker compose up --build -d`。数据保存在 `postgres-data` 卷中。备份 PostgreSQL 后再进行运维升级；`docker compose down -v` 会删除数据库数据卷，不应作为普通停止命令。

## Windows x64 测试版

构建机器需要 Windows x64、CPython 3.13、uv 和可联网的 PyPI。仓库锁定 PySide6 6.12.1 与 PySide6-Fluent-Widgets 1.11.3。只安装 PySide6 对应的 Fluent-Qt 发行包，避免其他 Qt binding 的同名 `qfluentwidgets` 模块覆盖。

在仓库根目录运行以下命令。构建地址直接通过环境变量提供，必须是部署域名的 HTTPS origin，不带路径、查询参数或凭据。构建脚本不会读取 `.env`，也不会把服务端 DeepSeek key 放进客户端。

```powershell
uv sync --extra build
$env:BGSA_SERVICE_URL = "https://bgsa.example.com"
uv run python scripts/build_windows_client.py
Remove-Item Env:BGSA_SERVICE_URL
```

脚本从 `pyproject.toml` 读取版本，输出 `dist/BGSA-Workbench-v<版本>-windows-x64.zip` 和对应 one-folder 目录。它会检查 Windows x64、CPython 3.13、PyInstaller 输出、Shiboken6 扩展、Qt Windows 平台插件与敏感文件名，并启动打包后的 exe 执行 Qt/Fluent-Qt smoke test。ZIP 不含安装程序或自动更新器。

客户端包内固定嵌入构建时提供的 HTTPS 地址。服务端版本范围与客户端 API 版本不兼容时，现有逻辑保留本机缓存和草稿并阻止写入。窗口显示客户端版本与测试版标记，连接状态会反映可用性。

本次打包与 Qt/Fluent-Qt smoke test 在 CPython 3.13 的 Windows 11 x64 上完成，Windows 10 尚未进行独立实机启动验证。Windows 10 兼容目标依据 Qt for Python 6.12 官方支持表，该版本支持 Windows 10 1809 及更新版本的 x86_64 系统和 Windows 11 x86_64，并且是最后一个支持 Windows 10 的 Qt 版本。PyInstaller 官方支持 Windows 8 及更新版本。锁文件中的 PySide6 与 Shiboken6 wheel 标记为 `cp310-abi3-win_amd64`，Fluent-Widgets wheel 标记为 `py3-none-any`。因此 Windows 10 1809+ 与 Windows 11 x64 是预期支持范围，但 Windows 10 实际启动仍需在目标设备确认。Qt 运行时还要求 Microsoft Visual C++ 运行时。

兼容性依据见 [Qt for Python 的 Windows 支持矩阵](https://doc.qt.io/qtforpython-6/overviews/qtdoc-windows.html) 和 [PyInstaller 支持平台说明](https://github.com/pyinstaller/pyinstaller/blob/develop/README.rst)。
