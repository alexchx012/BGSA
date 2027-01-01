# BGSA — AI 智能桌游配置助手

BGSA（Board Game Spec Assistant）是一款面向桌游制造询价场景的 AI 智能配置与预估报价系统。客户可通过自然语言多轮对话与结构化表单双向联动，逐步补全桌游配件清单（BOM）、比较三档配置方案并获取由服务端确定性引擎计算的预估报价；管理员可通过独立 Web 控制台管理访问授权、脱敏运行诊断与不可变报价规则版本。

## 产品范围与核心能力

| 能力域 | 实现范围 |
| --- | --- |
| **自然语言配置与多轮补全** | 服务端基于 LangChain 真实接入 DeepSeek 官方接口；支持意图抽取、缺失阻塞规格追问、数量口径澄清、推断值确认与字段级精准更新，不静默覆盖或误改其他条目。 |
| **结构化配件清单（BOM）** | 支持卡牌、骰子、木质配件、游戏板、包装盒、规则书六类标准配件及目录外“其他配件”；支持同类多条目独立管理、固定单位归一化（如“一打”→ 12 个）、未计价自定义属性与客户提供单价。 |
| **确定性报价与三档方案** | 报价金额完全由服务端确定性模块按基础单价、规格系数、边际数量阶梯与开机费精确计算（人民币分舍入），禁止模型编造价格；支持硬性约束锁定、经济型/标准型/精品型方案对比与预算冲突提示。 |
| **版本追溯与故障恢复** | 全写接口实施 `expected_version` 乐观锁与双标识幂等回执；支持字段级变更记录与反向撤销；Windows 客户端通过当前用户范围 DPAPI 加密保存会话、草稿与待确认操作，断网超时不自动重放。 |
| **安全隔离与管理后台** | DeepSeek API 密钥仅存于服务端运行环境，客户端包不包含任何模型密钥；管理控制台提供首登强制改密、访问主体额度与一次性明文访问密钥管理、脱敏 7 天 AI 诊断及报价规则草稿/预览/发布/回退。 |

## 技术栈概览

- **服务端**：Python 3.13、FastAPI、SQLAlchemy 2.0、Pydantic v2、LangChain（`langchain-openai` + DeepSeek 官方接口）、PostgreSQL 16（云端）/ SQLite（本地开发与测试）
- **桌面工作台**：PySide6 6.12.1 + PySide6-Fluent-Widgets 1.11.3
- **管理控制台**：React + TypeScript + Vite（构建后由 FastAPI 静态托管）
- **云端部署**：单机 Docker Compose（PostgreSQL 16 + FastAPI + Caddy 2.10 自动 HTTPS）

## 快速操作指南

### 1. 体验桌面客户端（Windows x64）

1. 前往本仓库 **GitHub Releases** 页面下载最新 Windows 客户端压缩包（`BGSA-Workbench-v<版本>-windows-x64.zip`）并解压至本地目录。
2. 双击运行 `BGSA.exe` 启动工作台（安装包已固定指向云端 HTTPS 服务，状态栏显示连接状态与版本号）。
3. **建立访问会话**：
   - 若服务端开启一次性试用模式，首次启动输入任意展示昵称即可进入并创建 1 个试用配置项目。
   - 若服务端关闭试用模式，进入主界面后点击顶部工具栏「访问密钥」，输入在管理后台签发的客户访问密钥兑换会话（密钥不保存）。
4. **核心体验路径**：
   - 点击「新建」创建配置项目，在左侧「AI 配置对话」勾选数据处理知情同意后，输入桌游生产套数与配件需求，观察右侧「BOM 与规格」联动更新及缺项追问；
   - 在右侧表单手动编辑配件、切换「三档方案」锁定硬性约束并生成经济型/标准型/精品型对比；
   - 在「报价明细与历史」点击「预览报价」与「保存本次报价」，并在「配置变更记录」中核对字段前后值及撤销能力。

### 2. 体验 Web 管理控制台

1. 浏览器访问管理后台地址，使用提供的管理员账号与密码登录（首次登录需按提示修改至少 12 位的新密码）。
2. 在「访问授权」区可切换全局一次性试用开关、调整访问主体项目额度、签发/轮换/暂停/撤销客户访问密钥或封禁主体（密钥明文仅展示一次）。
3. 在「配置项目」与「AI 诊断」区核对脱敏概要与 7 天白名单运行元数据（不包含对话原文、项目自由文本或模型原始输出）。
4. 在「报价规则」区编辑规则 JSON 草稿、预览示例差额并发布不可变新版本（或将历史版本重新发布为新版本实现回退）。

### 3. 本地源码启动与自动化验证（可选）

本地需安装 CPython 3.13、`uv` 与 Node.js 22+（完整部署与打包步骤见 [部署与使用指南](docs/deployment-and-packaging.md)）：

```powershell
# 启动本地服务端（先复制 .env.example 为 .env 并填写 DEEPSEEK_API_KEY 与管理员初始密码）
Copy-Item .env.example .env
uv sync --extra test
uv run uvicorn bgsa.server.app:app --host 127.0.0.1 --port 8000

# 另开终端启动桌面客户端（默认连接 http://127.0.0.1:8000）
uv run bgsa-workbench

# 运行全量确定性回归与管理台验证（不调用外部模型）
uv run --extra test python -m pytest -q
Set-Location admin-web; npm ci; npm test; npm run build
```

## 交付文档导航

| 交付主题 | 文档入口 | 内容摘要 |
| --- | --- | --- |
| **系统架构与数据库设计** | [docs/architecture-and-database.md](docs/architecture-and-database.md) | 整体分层架构、源码模块映射、领域聚合边界、17 张数据表 ER 与字典、乐观锁与级联清理设计。 |
| **AI 应用架构与接口说明** | [docs/ai-and-api.md](docs/ai-and-api.md) | LangChain + DeepSeek 编排链路、结构化响应协议、工具白名单与重试边界、错误码与可验证 HTTP 接口清单。 |
| **部署与客户使用指南** | [docs/deployment-and-packaging.md](docs/deployment-and-packaging.md) | 本地源码运行、单机 Docker Compose 云端部署、Windows 客户端打包、操作手册及连接/凭证/草稿/隐私边界。 |
| **评估结果、演示路径与开发记录** | [docs/evaluation-and-development.md](docs/evaluation-and-development.md) | 26 项确定性回归矩阵与测试结果、真实 DeepSeek 评估与调优记录、可执行演示脚本、已知限制及 AI 辅助开发历程。 |
| **确定性报价规则说明** | [docs/quote-rule-v1.md](docs/quote-rule-v1.md) | 初始版本 `simulated-v1` 的六类配件基础单价、开机费、规格系数、边际数量阶梯与舍入规范。 |
| **领域术语表** | [GLOSSARY.md](GLOSSARY.md) | 项目统一领域词汇（访问主体、配置项目、报价阻塞字段、候选操作、领域命令等）。 |
| **架构与技术决策记录** | [GitHub Issues（41 项）](https://github.com/alexchx012/BGSA/issues?q=is%3Aissue) · [Wayfinder 决策地图 #3](https://github.com/alexchx012/BGSA/issues/3) · [ADR 0001](docs/adr/0001-short-lived-production-deployment.md) · [ADR 0002](docs/adr/0002-structured-llm-responses-and-server-validated-commands.md) · [ADR 0003](docs/adr/0003-deterministic-versioned-quoting-and-options.md) · [ADR 0004](docs/adr/0004-client-security-versioning-and-privacy-boundary.md) | 以 GitHub Project 与 41 项 Issue（决策议题 #3–#25、规格 #26 及实现/加固/验收任务 #27–#43）为主体决策记录，以 4 篇 ADR 文档为辅沉淀核心架构取舍。 |
| **原始规格与回归矩阵** | [docs/specs/wayfinder-complete-spec.md](docs/specs/wayfinder-complete-spec.md) · [docs/testing/regression-matrix.json](docs/testing/regression-matrix.json) | 完整功能与安全收敛规格、26 项回归场景测试映射，以及原始评估报告（[evaluation/report.md](evaluation/report.md)）。 |
