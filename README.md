# BGSA

首个生产基础版本提供访问主体试用、服务端配置项目保存，以及 PySide6 原生工作台的项目切换与恢复流程。

## 本地启动

需要 CPython 3.13 和 `uv`。工作台固定使用 PySide6 6.12.1 与 PySide6-Fluent-Widgets 1.11.3，这组版本对应仓库现有的 Windows x64 PySide6 环境。不要在同一环境安装 PyQt、PySide2 或 PyQt6 的 Fluent Widgets 发行包，它们共用 `qfluentwidgets` 导入名。

```powershell
uv sync --extra test
uv run uvicorn bgsa.server.app:app --host 127.0.0.1 --port 8000
```

另开终端启动 Windows 工作台。打包构建需将 `src/bgsa/client/settings.py` 中的服务地址改为部署用的固定 HTTPS 地址，再生成客户端构建产物。

```powershell
uv run bgsa-workbench
```

首次启动时输入一个展示昵称。服务端签发访问主体凭证，工作台使用当前 Windows 用户范围的 DPAPI 加密保存。创建和保存的配置项目内容保存在服务端。

## 服务端设置

开发环境默认使用工作目录下的 SQLite 文件 `bgsa.db`。设置 `BGSA_DATABASE_URL` 可切换到 PostgreSQL，例如 `postgresql+psycopg://user:password@localhost/bgsa`。服务启动时创建当前基础版本需要的表。

`BGSA_TRIAL_MODE` 默认开启。关闭后，新访问主体没有客户访问密钥和项目额度时不能创建配置项目。已有主体仍可读取已保存项目。`create_app` 的项目额度参数用于受控测试和服务端授权接入。

工作台不提供服务地址编辑或多服务切换。源码中的地址固定为本地开发 API，部署构建时需要写入实际 HTTPS 地址。

## 验证

```powershell
uv run pytest -q
```

回归覆盖试用项目额度、主体凭证隔离、服务重启后的项目恢复，以及原生工作台的创建、切换和保存行为。
