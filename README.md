# BGSA

首个生产基础版本提供访问主体试用、服务端配置项目保存，以及 PySide6 原生工作台的项目切换与恢复流程。

## 本地启动

需要 CPython 3.13 和 `uv`。工作台固定使用 PySide6 6.12.1 与 PySide6-Fluent-Widgets 1.11.3，这组版本对应仓库现有的 Windows x64 PySide6 环境。不要在同一环境安装 PyQt、PySide2 或 PyQt6 的 Fluent Widgets 发行包，它们共用 `qfluentwidgets` 导入名。

```powershell
Copy-Item .env.example .env
# 编辑 .env，填写 DEEPSEEK_API_KEY 和首次启动用的 BGSA_ADMIN_INITIAL_PASSWORD
uv sync --extra test
uv run uvicorn bgsa.server.app:app --host 127.0.0.1 --port 8000
```

`.env` 会在服务启动时自动加载，已在 PowerShell 等进程环境中设置的变量优先。该本地文件已被 Git 忽略，不要把 API key 或密码复制到 `.env.example`。管理员账号只在数据库首次创建时读取初始密码，已有账号不会因修改该变量而重置。

另开终端启动 Windows 工作台。开发环境默认连接本地 API。

```powershell
uv run bgsa-workbench
```

首次启动时输入一个展示昵称。服务端签发访问主体凭证，工作台使用当前 Windows 用户范围的 DPAPI 加密保存。创建和保存的配置项目内容保存在服务端。

## 服务端设置

开发环境默认使用工作目录下的 SQLite 文件 `bgsa.db`。设置 `BGSA_DATABASE_URL` 可切换到 PostgreSQL，例如 `postgresql+psycopg://user:password@localhost/bgsa`。服务启动时创建当前基础版本需要的表。

`BGSA_TRIAL_MODE` 默认开启。关闭后，新访问主体没有客户访问密钥和项目额度时不能创建配置项目。已有主体仍可读取已保存项目。`create_app` 的项目额度参数用于受控测试和服务端授权接入。

### 管理控制台

首次启动服务前，通过环境变量设置管理员账号和初始密码。初始密码只在服务端首次创建管理员时使用，管理员首次登录后必须更换。

```powershell
$env:BGSA_ADMIN_USERNAME = "admin"
$env:BGSA_ADMIN_INITIAL_PASSWORD = "替换为安全的初始密码"
uv run uvicorn bgsa.server.app:app --host 127.0.0.1 --port 8000
```

另开终端启动 React 管理控制台。Vite 会将 API 请求转发给本地 FastAPI 服务。

```powershell
Set-Location admin-web
npm ci
npm run dev
```

访问 `http://localhost:5173`。执行 `npm run build` 后，FastAPI 会在存在 `admin-web/dist` 时提供构建好的管理页面。客户访问密钥只在签发或重新发放的响应中显示。客户工作台可用一次性密码输入将密钥兑换为访问会话，只有会话凭证会保存到 Windows DPAPI 中。

工作台不提供服务地址编辑或多服务切换。开发环境默认连接本地 API。打包构建时通过 `BGSA_SERVICE_URL` 环境变量注入部署用的固定 HTTPS 地址，无需修改客户端源码。云端部署和 Windows 客户端构建见 [部署与打包](docs/deployment-and-packaging.md)。

### 标准配件报价

标准配件报价由服务端确定性模块计算，不调用模型生成价格。服务使用不可变报价规则版本，初始版本为 `simulated-v1`，每条报价都保存规则版本、输入配置快照和报价明细。管理员可保存规则草稿、预览示例新旧金额差异，再明确发布新版本；需要回退时，旧规则内容会作为新的规则版本发布。当前报价和历史报价分别显示其规则版本。基础单价、规格系数、数量阶梯和开机费见 [模拟报价规则 v1](docs/quote-rule-v1.md)。

### AI 配置对话

AI 对话通过服务端的 LangChain 与 DeepSeek OpenAI 兼容接口运行。仅服务端读取 `DEEPSEEK_API_KEY`，可用 `DEEPSEEK_BASE_URL` 和 `DEEPSEEK_MODEL` 覆盖默认接口地址与模型。默认关闭模型思考输出，UI 只展示面向客户的回复。

每个客户消息带项目 `expected_version`、`X-Operation-Id` 和 `Idempotency-Key`。配件写入由服务端逐项校验并单独提交，最多执行五项串行工具操作。遇到目标或规格歧义时，模型应先询问。模型故障不会回滚已经提交的配件，客户可从项目的服务端对话历史恢复已保存消息。

## 验证

```powershell
uv run --extra test python -m pytest -q
Set-Location admin-web
npm test
npm run build
```

### 运行确定性回归与真实模型评估

确定性回归矩阵位于 `docs/testing/regression-matrix.json`。它逐项映射到 #26 的 26 个场景，`pytest` 会验证矩阵中的场景编号和测试引用。完整 Python 测试不会调用外部模型。

真实 DeepSeek 评估独立运行。先在本机被 Git 忽略的 `.env` 中配置 `DEEPSEEK_API_KEY`，以及可选的 `DEEPSEEK_BASE_URL` 和 `DEEPSEEK_MODEL`。服务端脚本只接受官方 `https://api.deepseek.com` 地址，并按场景顺序运行十项；每项仍受服务端五次串行工具上限约束。

```powershell
$evaluationFile = "evaluation/results/deepseek-$(Get-Date -Format 'yyyy-MM-dd-HHmmssfff').json"
uv run --env-file .env python scripts/run_deepseek_evaluation.py --run-live `
  --output $evaluationFile
```

结果以 UTF-8 JSON 保存，按场景检查结构化状态、权限违规和金额违规，并在每个场景后写入检查点。每次新评估使用新的输出路径；复用已有路径会恢复该检查点，已完成的报告不会自动重新运行。中断后在同一 PowerShell 会话重复命令即可继续；若重新打开终端，先把 `$evaluationFile` 设为原报告路径。若需重试失败场景并保留旧尝试记录，添加 `--retry-failed`。`.env`、密钥和报告中的评估提示不得包含真实客户内容。

回归覆盖管理员强制改密、密钥发放/暂停/撤销/轮换、主体封禁与数据保留、客户密钥会话、试用政策和项目额度、规则草稿验证与报价差异预览、发布和回退后的历史版本、标准报价阻塞/阶梯/历史版本、AI 对话历史恢复、工具写入版本与幂等、五次串行操作上限、故障时已提交变更保留，以及原生工作台报价与对话查看。管理台单测覆盖首登改密、密钥明文关闭后的清除行为和规则发布流程。
