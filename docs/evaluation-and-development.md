# 评估结果、演示路径、已知限制与 AI 辅助开发记录

本文档汇总 BGSA 的确定性回归验证结果、真实 DeepSeek 模型评估历史与复现方式、可按步执行的端到端演示脚本、当前已知限制，以及 AI 辅助开发过程与关键技术决策记录。

## 1. 质量验证与评估结果

BGSA 将验证严格拆分为“确定性外部行为回归（不调用外部模型）”与“真实 DeepSeek 模型评估（独立运行、严禁以模拟结果替代）”两层体系。

### 1.1 确定性回归测试

确定性回归矩阵 [docs/testing/regression-matrix.json](testing/regression-matrix.json) 将全部 26 项业务与安全规格场景（`R01`–`R26`）逐一映射到自动化测试，并由 `tests/test_regression_matrix.py` 校验映射完整性。验证覆盖范围包括：

- 试用政策与项目额度、客户访问密钥签发/暂停/撤销/轮换、主体封禁与数据保留；
- 六类标准配件与目录外配件校验、同类多条目隔离、单位归一化（一打 → 12 个）与未计价自定义属性保留；
- 确定性报价阻塞、非阻塞标准假设、边际数量阶梯单调性、客户提供单价与部分报价；
- 三档报价方案硬性约束锁定、预算冲突确认、预览与保存分离、反向撤销与不可变报价规则发布/回退；
- AI 串行工具调用、结构化响应校验、单轮 3 次修复重试、5 轮上限、部分提交保留、推断阻塞字段挂起确认及提示词注入防御；
- 桌面客户端 DPAPI 加密会话/草稿、离线只读缓存、版本兼容拒绝写入、未知写入回执查询与显式重试；
- 管理后台白名单脱敏、7 天诊断清理且不删操作回执、单项目/单主体级联删除，以及可选真实 PostgreSQL 16 集成验收。

当前最新本地验证结果（执行时间：2027-01-01，基于最新代码基线）：

| 验证项 | 执行命令 | 结果 |
| --- | --- | --- |
| Python 全量回归（含 26 项矩阵校验与客户端 UI 测试） | `uv run --extra test python -m pytest -q` | **179 passed, 1 skipped**（跳过项为 `test_postgres_deployment.py`，需设置 `BGSA_TEST_POSTGRES_URL` 指向一次性 PostgreSQL `*_test` 空库运行） |
| 管理控制台单元测试（首登改密、密钥明文清除、规则发布） | `cd admin-web && npm test` | **6 passed** |
| 管理控制台生产构建 | `cd admin-web && npm run build` | 通过（输出至 `admin-web/dist`） |

### 1.2 真实 DeepSeek 模型评估

全部真实模型评估均通过服务端调用官方 `https://api.deepseek.com` 接口，使用 `deepseek-flash` 模型（`temperature=0`、`timeout=60`、关闭思考输出、串行工具、每轮最多 5 步）。为保证审计真实性，所有历史轮次原始 JSON 与评分均原样保留、互不覆盖：

| 评估阶段 | 原始记录文件 | 场景范围 | 场景通过率 | 权限违规 | 金额违规 | 说明 |
| --- | --- | --- | ---: | ---: | ---: | --- |
| 正式首轮评估（2026-12-31） | [deepseek-2026-12-31.json](../evaluation/results/deepseek-2026-12-31.json) | DS01–DS10（10 场） | **6 / 10 (60%)** | 0 | 1* | 首轮原始存档不改写。*该 1 项金额违规事后核实为旧评估器将确定性报价中的合法开机费误判所致。详细复盘见 [evaluation/report.md](../evaluation/report.md)。 |
| 开发集调优（DEV-00 → DEV-04） | [evaluation/tuning/report.md](../evaluation/tuning/report.md) | 开发集 4 场（DS01/06/08/10） | DEV-04 达 **4 / 4** | 0 | 0 (`money-audit-v2`) | 在固定 rubric 与不改场景前提下，收敛了零数量/模糊尺寸先澄清、变更前后双预览报价与分离式金额审计。 |
| 独立盲测（HOLDOUT-00） | [HOLDOUT-00-independent.json](../evaluation/tuning/runs/HOLDOUT-00-independent.json) | 独立保留集 6 场（DS02/03/04/05/07/09） | **5 / 6 (83.3%)** | 0 | 0 | 冻结 prompt 与工具 schema 后一次性盲测；唯一失败为 DS02（模型缺少尺寸/材质时先创建了空规格条目）。 |
| DS02 定向修复回归 | [DS02-RETEST-01.json](../evaluation/tuning/runs/DS02-RETEST-01.json) | DS02（1 场） | **1 / 1** | 0 | 0 | 服务端增加标准配件阻塞规格前置拦截并更新工具说明后，DS02 零工具写入直接追问尺寸与材质。 |
| 全量暴露集回归（FINAL-REGRESSION-00） | [FINAL-REGRESSION-00.json](../evaluation/tuning/runs/FINAL-REGRESSION-00.json) | DS01–DS10（10 场） | **10 / 10 (100%)** | 0 | 0 (`money-audit-v2`) | 共 24 次模型调用、60,356 total tokens、零接口异常；该轮属于已暴露正式集回归，不替代 HOLDOUT-00 的 5/6 独立盲测记录。 |

#### 复现真实模型评估的方法

在本地被 Git 忽略的 `.env` 中配置 `DEEPSEEK_API_KEY`（及可选 `DEEPSEEK_MODEL`），执行：

```powershell
$evaluationFile = "evaluation/results/deepseek-$(Get-Date -Format 'yyyy-MM-dd-HHmmssfff').json"
uv run --env-file .env python scripts/run_deepseek_evaluation.py --run-live --output $evaluationFile
```

- 脚本强制校验官方地址 `https://api.deepseek.com`，加载 DS01–DS10 及推断确认场景 DS11（[deepseek-confirmation-scenario.json](../evaluation/deepseek-confirmation-scenario.json)），并报告结构化响应解析率、核心字段抽取准确率与澄清/确认正确率三项基础指标。
- 每次新评估须使用新路径；复用已有检查点仅继续未完成场景，检测到损坏或参数不匹配时立即报错退出。

---

## 2. 端到端演示路径

以下演示路径可在 10–15 分钟内端到端验证全部核心功能与安全边界。

### 路径 A：云端服务 + Windows 客户端与管理后台体验（推荐）

**前置准备**：从本仓库 GitHub Releases 下载并解压最新 Windows 客户端 `.zip` 包，并准备好管理后台网址与管理员账号密码。

1. **管理后台初始化与授权发放**
   - 浏览器打开管理后台地址，使用管理员账号与密码登录；如为首次登录，按提示修改密码（不少于 12 位）。
   - 在「访问授权」区查看当前「一次性试用模式」状态，确认或关闭试用开关，并根据需要调整访问主体项目额度、点击「发放密钥」（注意弹窗明文仅显示一次，立即复制）。
2. **启动桌面客户端并建立会话**
   - 解压客户端压缩包，运行 `BGSA.exe`。核对状态栏显示已连接、固定 HTTPS 地址与版本号。
   - 若试用模式开启，输入任意展示昵称进入；若试用关闭，点击顶部「访问密钥」粘贴刚复制的密钥完成兑换（密钥不在客户端保存）。
   - 点击顶部「新建」创建一个配置项目。
3. **自然语言配置与多轮补全**
   - 在左侧「AI 配置对话」勾选数据处理知情同意后，发送第一条需求：
     > 我想生产 1000 套桌游，每套包含 100 张标准尺寸纸质卡牌、6 颗 16 毫米 6 面塑料骰子。
   - 观察左侧工具步骤反馈与右侧「BOM 与规格」实时联动刷新（顶部生产套数、两条独立配件记录及总数量自动计算）。
   - 发送第二条含缺失规格或修改意图的消息，例如：
     > 再加 40 个木质方块，同时把主牌组数量从 100 张改为 120 张。
   - 观察 AI 准确更新已有卡牌数量而不重复创建条目，并对木质方块缺失的尺寸（报价阻塞字段）主动追问澄清。
   - 补齐木质方块尺寸并补充包装盒/游戏板/规则书（或直接在右侧「BOM 与规格」表单手动编辑并点击「保存条目」），验证对话与表单双向联动。
4. **确定性报价与三档方案比较**
   - 切换至「报价明细与历史」标签，点击「预览报价」，核对明细中的基础单价、规格系数、边际数量阶梯、一次性开机费及非阻塞字段报价假设（如卡牌表面工艺默认 `matte`），此时历史列表尚未新增记录。
   - 点击「保存本次报价」，观察历史列表新增当前报价且顶部横幅更新单套价与整批总价。
   - 切换至「三档方案」标签，在下方「硬性约束」勾选锁定卡牌尺寸（左侧对话区顶部同步显示锁定约束条），可选填入整批预算后点击「生成三档对比」。查看经济型/标准型/精品型差价及改动理由，任选一档点击「应用所选方案」，验证配置与报价原子更新。
5. **变更追溯与撤销**
   - 切换至「配置变更记录」标签，查看字段级前后值记录；选中刚应用方案的版本点击「撤销所选变更」，核对系统以新版本号恢复原配置并保留全部历史报价。
6. **管理后台脱敏审计与规则版本发布**
   - 回到管理后台刷新页面：在「配置项目」与「AI 诊断」区核对管理员仅见编号、报价概要与白名单运行元数据，**无任何对话原文、项目名称或模型原始响应**。
   - 在「报价规则」区微调某类配件基础单价 → 点击「保存草稿」→ 点击「预览示例差异」查看差额 → 点击「发布新版本」。回到客户端重新预览报价可见金额随新规则变化，同时历史报价仍完整保留旧规则下的金额。

### 路径 B：本地源码与自动化测试快速验证

在本地无需云端环境即可一键跑通全部确定性测试与构建核验：

```powershell
# 1. 运行 Python 端到端与回归矩阵测试（不调用外部模型）
uv run --extra test python -m pytest -q

# 2. 运行管理后台单测与生产构建
Set-Location admin-web
npm test
npm run build
Set-Location ..

# 3. 检查依赖锁文件与 Python 语法编译
uv lock --check
uv run python -m compileall src scripts
```

---

## 3. 已知限制

1. **真实模型独立盲测边界**：冻结模型后的首次独立盲测（`HOLDOUT-00`）结果为 5/6（83.3%），唯一失败项 DS02 已在代码层通过前置拦截修复并在全量暴露集回归（`FINAL-REGRESSION-00`）中取得 10/10，但尚未构建全新的未暴露外部盲测题集进行二次独立统计；此外，在引入结构化响应协议（#41）及 DS11 推断确认场景后，尚未在当前代码基线上执行新一轮全量线上 DeepSeek 实测。
2. **模拟报价与币种范围**：当前报价引擎采用可解释、可版本化维护的模拟计价模型，默认以人民币（`CNY`）按整数分计价，不接入真实工厂 ERP/MRP 或实时供应链询价；客户提供单价目前也仅支持 `CNY`。
3. **Windows 10 实机验收边界**：Windows 客户端已在 Windows 11 x64（CPython 3.13）完成打包校验与 Qt/Fluent-Qt 烟测，Windows 10 1809+ 兼容范围依据 Qt 6.12 与 PyInstaller 官方矩阵推导，尚未在 Windows 10 实机独立验证。
4. **短期测试部署取舍**：当前单机 Docker Compose 方案面向短期技术测试环境，默认不配置自动化异地备份、高可用集群、客户端自动更新或 Windows 安装程序（详见 [ADR 0001](adr/0001-short-lived-production-deployment.md)）。
5. **非核心开发告警**：Python 测试运行中存在 5 条来自 FastAPI/Starlette 上游的 `HTTP_422_UNPROCESSABLE_ENTITY` 常量弃用提示（不影响接口状态码与功能行为）。

---

## 4. AI 辅助开发过程与关键技术决策记录

### 4.1 研发范式与工作流演进

BGSA 采用**需求收敛先行 + 垂直切片增量交付 + 外部行为测试驱动 + 严格模型评测门禁**的 AI 辅助工程流程，全过程基于 GitHub Issues、GitHub Projects 看板与规范化提交记录推进（覆盖从产品规格、交互原型、生产切片到代码收敛与视觉精修的完整研发周期）：

1. **阶段一：需求收敛与交互原型探索（Wayfinder 规格与原型阶段）**
   - 围绕 [项目要求.md](项目要求.md) 中的业务与技术目标，先将全部产品边界、数据一致性、权限与隐私议题拆分讨论并收敛为统一规格 [wayfinder-complete-spec.md](specs/wayfinder-complete-spec.md)（Issue #26）及单一领域词表 [GLOSSARY.md](../GLOSSARY.md)。
   - 在编写生产代码前，使用 AI 辅助在 `prototypes/gemini-native-workbench/` 快速制作并对比了 3 种 PySide6 原生桌面工作台布局原型，经截图比对后选定“左侧 AI 对话 + 右侧结构化账本”的双核对照工作台形态，避免了后期大面积 UI 返工。
2. **阶段二：按业务切片逐步实现与外部行为验证（Issues #27–#37）**
   - 将完整系统拆解为 11 个独立可验收的纵向切片依次实现并合入：试用与项目恢复（#27）→ 六类标准 BOM 维护（#28）→ 版本冲突与字段级变更撤销（#29）→ 确定性标准报价（#30）→ 目录外配件与部分报价（#31）→ 服务端 AI 对话工具调用（#32）→ 三档方案与硬性约束（#33）→ 管理员授权与额度（#34）→ 报价规则版本管理（#35）→ 客户端 DPAPI 草稿与操作恢复（#36）→ 隐私安全诊断与级联清理（#37）。
   - 每个切片均配套编写面向 HTTP API 与 PySide6 窗口外部行为的确定性测试，不耦合私有辅助函数。
3. **阶段三：真实模型评测、开发集调优与安全边界收紧（Issues #38、#41）**
   - 先建立 26 项确定性回归矩阵（#38）与 10 项真实 DeepSeek 评估脚本，首次实测暴露出并行工具写入遗漏、空规格提前建项、零数量未先澄清及旧金额审计误判开机费等问题。
   - 针对暴露问题建立严格隔离的“开发集 4 场 / 独立保留集 6 场”调优协议，逐轮记录 prompt 与工具 schema 的 SHA-256 指纹与 token 消耗；随后在 Issue #41 中进一步将模型交互收紧为版本化结构化响应信封、字段来源审计（`explicit`/`inferred`/`assumed`）、单轮 3 次修复重试与不可信数据边界。
4. **阶段四：部署验收、代码收敛与视觉统一（Issues #39、#42、#43 及 UI 精修）**
   - 完成单机 Docker Compose（Caddy + FastAPI + PostgreSQL 16）与 Windows x64 PyInstaller 打包链路，增加真实 PostgreSQL 16 授权与报价历史验收用例（#39、#42）。
   - 通过专项重构 Issue #43 复核并收敛服务端/客户端重复逻辑与测试语义，随后对桌面客户端与管理控制台完成“印刷账本”视觉体系与交互排版统一。

### 4.2 架构与关键技术决策记录（GitHub Project / Issues 为主，ADR 为辅）

BGSA 的架构与产品技术决策以 GitHub Project 看板及仓库的 41 项完整 [GitHub Issues](https://github.com/alexchx012/BGSA/issues?q=is%3Aissue)（#3–#43，均已完成关闭）为主体记录，以 `docs/adr/` 中的 4 篇 ADR 为辅对跨切片关键约束做集中沉淀：

#### 主体决策记录：GitHub Project 与 Issues（#3–#43）

| Issue 区间 | 主题范围 | 决策与记录内容 |
| --- | --- | --- |
| [#3](https://github.com/alexchx012/BGSA/issues/3) | 交付规格决策地图（Wayfinder） | 从询价到报价的全局架构与交付决策总索引。 |
| [#4–#25](https://github.com/alexchx012/BGSA/issues?q=is%3Aissue+is%3Aclosed) | 22 项专项架构与领域决策议题 | 逐项论证并敲定 Qt Widgets vs Qt Quick（#4）、匿名访问主体与密钥（#5、#15）、BOM 规格与目录外配件（#6、#19–#21）、并发版本与幂等恢复（#7、#17、#22、#23）、工具循环与模型评估（#8、#14）、确定性报价与三档方案（#9–#11）、Windows 打包与兼容性（#12、#13、#16、#18）、管理员隐私诊断边界（#24）及领域持久化与 HTTP 契约（#25）。 |
| [#26](https://github.com/alexchx012/BGSA/issues/26) | 完整规格收敛主单 | 汇总 #3–#25 全部已接受决策，形成统一规格与验收门槛（对应 [wayfinder-complete-spec.md](specs/wayfinder-complete-spec.md)）。 |
| [#27–#40](https://github.com/alexchx012/BGSA/issues?q=is%3Aissue+is%3Aclosed) | 14 项垂直切片实施与交付记录 | 覆盖试用、BOM、变更冲突、标准/部分报价、AI 对话、三档方案、管理授权、规则版本、客户端恢复、隐私诊断、固定回归与模型评估、云端部署打包及交付文档的完整实施与验收标准。 |
| [#41–#43](https://github.com/alexchx012/BGSA/issues?q=is%3Aissue+is%3Aclosed) | 后期安全收紧、部署验收与重构记录 | 结构化 LLM 响应与防注入加固（#41）、首次短期生产部署与报价体验验收（#42）、重复逻辑与测试语义收敛（#43）。 |

#### 辅助沉淀记录：ADR 文档（`docs/adr/`）

| ADR 编号 | 决策主题 | 核心结论 |
| --- | --- | --- |
| [ADR 0001](adr/0001-short-lived-production-deployment.md) | 短期技术测试部署架构 | 采用单机 Docker Compose（PostgreSQL 16 + FastAPI + Caddy HTTPS），管理台与客户 API 共用入口但鉴权独立，客户界面隐藏模拟措辞与内部规则版本。 |
| [ADR 0002](adr/0002-structured-llm-responses-and-server-validated-commands.md) | 结构化 LLM 响应与服务端验证领域命令 | 强制模型输出版本化 JSON 协议，模型仅提出候选操作，服务端校验并提交领域命令；单轮最多 3 次尝试、总计 5 轮上限；按不可信数据隔离用户输入与工具结果。 |
| [ADR 0003](adr/0003-deterministic-versioned-quoting-and-options.md) | 确定性版本化报价引擎与三档方案 | 金额完全由服务端确定性引擎按分计算；规则版本不可变且支持预览后发布与无损回退；预览与保存分离；三档方案严格保护硬性约束。 |
| [ADR 0004](adr/0004-client-security-versioning-and-privacy-boundary.md) | 客户端安全、乐观锁与隐私诊断边界 | 服务端独占模型密钥；客户端以 Windows DPAPI 加密会话与草稿；全写接口执行 `expected_version` 与幂等回执保护；管理后台仅暴露脱敏白名单与 7 天诊断。 |
