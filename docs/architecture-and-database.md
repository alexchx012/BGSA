# 系统架构与数据库设计

本文档说明 BGSA（Board Game Spec Assistant，AI 智能桌游配置助手）的整体系统架构、核心组件职责、领域模型与数据库表设计，以及支撑并发一致性、访问隔离与隐私边界的关键机制。文中领域术语遵循 [GLOSSARY.md](../GLOSSARY.md)。

## 1. 系统总体架构

BGSA 采用“原生桌面工作台 + 服务端单一业务权威 + 网页管理控制台”的三端协同架构。全部业务状态持久化、BOM 规格校验、确定性报价计算以及大语言模型调用均收口于 FastAPI 服务端，桌面客户端与管理控制台均不持有模型 API 密钥，也不作为业务数据权威。

```text
+----------------------------------+        +----------------------------------+
|     Windows 原生客户端工作台       |        |        Web 管理员控制台         |
|  PySide6 + PySide6-Fluent-Widgets|        |     React 18 + TypeScript + Vite |
|  - 双核对照布局（AI 对话 / 账本）  |        |  - 授权与额度 / 试用模式开关      |
|  - 本地 DPAPI 加密会话与草稿      |        |  - 脱敏项目概要 / 7 天 AI 诊断    |
|  - 乐观版本冲突与待确认操作恢复    |        |  - 报价规则草稿 / 预览 / 发布回退  |
+-----------------+----------------+        +-----------------+----------------+
                  | HTTPS (Bearer 客户会话)                    | HTTPS (Bearer 管理员会话)
                  | X-Client-API-Version / 幂等头              |
                  +---------------------+----------------------+
                                        |
                                        v
                     +-------------------------------------+
                     |     Caddy 2.10 HTTPS 反向代理        |
                     |  TLS 自动签发续期 · zstd/gzip 压缩   |
                     +------------------+------------------+
                                        | 容器私有网络
                                        v
+------------------------------------------------------------------------------+
|                         FastAPI 服务端 (bgsa.server)                          |
|                                                                              |
|  +-----------------------+  +-----------------------+  +------------------+  |
|  | 认证授权与版本兼容中间件 |  |  配置项目与 BOM 引擎   |  |  变更与幂等控制   |  |
|  | (app.py)              |  |  (bom.py / app.py)    |  |  (app.py)        |  |
|  +-----------------------+  +-----------------------+  +------------------+  |
|                                                                              |
|  +-----------------------+  +-----------------------+  +------------------+  |
|  |  确定性报价与三档方案   |  |  AI 结构化编排适配层   |  | 脱敏诊断与清理任务 |  |
|  | (quotes.py /          |  |  (chat.py)            |  | (lifespan 后台)  |  |
|  |  quote_options.py)    |  |  LangChain Tool Loop  |  | 7 天滚动保留      |  |
|  +-----------------------+  +-----------+-----------+  +------------------+  |
+----------------------+------------------+------------------------------------+
                       | SQLAlchemy 2.0   | HTTPS (服务端独占 DEEPSEEK_API_KEY)
                       v                  v
          +------------------------+   +----------------------------------+
          | PostgreSQL 16 (云端)   |   |  DeepSeek 官方 OpenAI 兼容接口    |
          | SQLite (本地开发/测试) |   |  https://api.deepseek.com        |
          +------------------------+   +----------------------------------+
```

### 1.1 主要模块与源码映射

| 分层 | 模块路径 | 核心职责 |
| --- | --- | --- |
| 契约层 | `src/bgsa/api_contract.py` | 定义服务端与客户端共享的 `API_CONTRACT_VERSION` 与 `X-Client-API-Version` 版本头常量。 |
| 服务端入口与 API | `src/bgsa/server/app.py` | FastAPI 应用工厂、版本兼容中间件、双通道 Bearer 鉴权、项目/BOM/报价/对话/管理后台全部端点、乐观锁与幂等提交、定时诊断清理。 |
| 持久化模型 | `src/bgsa/server/database.py` | SQLAlchemy 2.0 声明式 ORM 模型（共 17 张表）、引擎与会话工厂、幂等建表与最小列迁移逻辑。 |
| BOM 领域校验 | `src/bgsa/server/bom.py` | 六类标准配件与目录外“其他配件”的严格 Pydantic schema、固定单位归一化（如“一打”换算为 12 个）、客户提供单价规范化及总数量派生计算。 |
| 确定性报价引擎 | `src/bgsa/server/quotes.py` | 报价阻塞字段判定、非阻塞字段标准假设注入、基础单价/规格系数/边际数量阶梯/开机费精确计算（整数分与半入法舍入）、规则 schema 校验。 |
| 三档方案派生 | `src/bgsa/server/quote_options.py` | 客户硬性约束校验、基于当前规则规格系数自动生成经济型/标准型/精品型候选配置与差价解释、预算冲突检测。 |
| AI 编排层 | `src/bgsa/server/chat.py` | LangChain 串行工具调用循环、版本化结构化响应信封校验、单轮最多 3 次纠错重试与总计 5 轮上限控制、不可信数据隔离与确定性文本合成。 |
| 桌面客户端 | `src/bgsa/client/` | `main.py`（启动与烟测）、`window.py`（双核对照主窗口）、`workbench.py`（状态机与写操作恢复）、`api.py`（HTTP 封装与兼容检查）、`credentials.py` & `local_state.py`（Windows DPAPI 加密）、`widgets.py` & `theme.py`（Fluent-Qt 扩展控件与主题）。 |
| 管理控制台 | `admin-web/src/` | React + TypeScript + Vite 单页应用，涵盖管理员登录、首登强制改密、试用开关、访问主体/密钥/额度管理、脱敏项目概要、7 天 AI 诊断日志及报价规则草稿/预览/发布/回退。构建产物由 FastAPI 静态挂载。 |
| 部署与打包 | `Dockerfile`、`compose.yaml`、`deploy/Caddyfile`、`scripts/build_windows_client.py` | 多阶段容器镜像构建、单机 Compose 编排（PostgreSQL 16 + FastAPI + Caddy），以及 Windows x64 PyInstaller one-folder 打包与自检脚本。 |

## 2. 领域模型与聚合边界

BGSA 采用单领域设计，核心边界围绕**访问主体（Subject）**、**配置项目（Project）**与**报价规则版本（QuoteRuleVersion）**三个中心展开：

1. **访问主体聚合**：作为授权、隔离与项目额度的归属主体。展示昵称仅用于界面呈现；主体拥有独立状态（`active` / `banned`）、项目额度（`project_limit` / `projects_created`）、至多一把当前**客户访问密钥（AccessKey）**及若干**访问主体会话（CustomerSession）**。
2. **配置项目聚合**：作为业务编辑、乐观锁版本号（`version`）、变更追溯与对话恢复的聚合根。项目下挂：
   - **配件清单（BOM）**：以结构化 JSON 保存在 `projects.content["bom"]` 中，分离保存 `production_set_count`（生产套数）与各配件条目的 `quantity_per_set`（单套数量），`total_quantity`（整批总数量）由服务端按需计算，不持久化冗余值；同时维护 `hard_constraints` 与 `current_quote_id` 指针。
   - **配置变更记录（ConfigurationChange）**：按 `(project_id, version)` 唯一记录字段级前后值及可选 `undo_of` 反向补偿来源。
   - **对话消息（ConversationMessage）**与**待确认候选操作（PendingChatCandidate）**：保存客户可见对话历史，以及 AI 推断阻塞字段时挂起的单条待确认候选操作。
   - **报价记录（Quote）**：保存历史及当前所有已确认报价快照，绑定不可变 `rule_version`、`input_snapshot` 与 `line_items`。
   - **幂等操作回执（OperationReceipt）**：按 `(subject_id, operation_id, step_id)` 保存请求指纹与原始响应，支撑客户端断网/超时后的状态查询与安全重放。
3. **报价规则版本管理**：由不可变版本表 `quote_rule_versions`、单行生效指针 `quote_rule_state`（`id=1`）与单行草稿表 `quote_rule_drafts`（`id=1`）共同构成，确保草稿编辑和示例预览不干扰在线报价，发布与回退均产生新的不可变版本。
4. **管理员支撑与脱敏诊断**：`admin_accounts`、`admin_sessions` 与 `trial_policy` 为系统管理支撑表；`admin_diagnostics` 仅存储白名单运行指标并按 7 天窗口滚动清理。

## 3. 数据库设计与表关系

系统在云端生产测试环境使用 PostgreSQL 16，本地开发与自动化测试默认使用 SQLite（均通过 SQLAlchemy 2.0 统一访问）。服务端在启动生命周期（`lifespan`）中执行 `initialize_schema`，自动创建缺失表并初始化全局试用政策、默认报价规则版本 `simulated-v1` 及引导管理员账号。

### 3.1 实体关系图（ER）

```text
subjects (1) ──────< (0..1) subject_access
   │   │
   │   ├──────< (0..1) access_keys ──────< (0..N) customer_sessions
   │   ├──────< (0..N) customer_sessions
   │   ├──────< (0..N) operation_receipts >────── (0..1) projects
   │   ├──────< (0..N) admin_diagnostics  >────── (1)    projects
   │   └──────< (0..N) projects
   │                      │
   │                      ├──────< (0..N) configuration_changes
   │                      ├──────< (0..N) quotes
   │                      ├──────< (0..N) conversation_messages
   │                      └──────< (0..1) pending_chat_candidates

admin_accounts (1) ──< (0..N) admin_sessions
       │
       └──────────────< (0..N) quote_rule_versions (1) ──< (0..1) quote_rule_state
                                    (singleton draft: quote_rule_drafts)

trial_policy (singleton row: id = 1)
```

### 3.2 核心数据表字典

#### 客户访问与授权表

| 表名 | 主键与唯一约束 | 关键字段 | 业务说明 |
| --- | --- | --- | --- |
| `subjects` | PK `id`; UK `credential_hash` | `nickname`, `credential_hash`, `project_limit`, `projects_created`, `created_at` | 访问主体主表。`projects_created` 通过条件 `UPDATE ... WHERE projects_created < authorized_limit` 原子扣减额度。 |
| `subject_access` | PK/FK `subject_id` | `status` (`active` / `banned`) | 主体封禁状态表。封禁时同步撤销该主体全部 `customer_sessions` 并轮换 `subjects.credential_hash`。 |
| `access_keys` | PK `id`; UK `subject_id`, `key_hash` | `subject_id`, `key_hash`, `status` (`active`/`paused`/`revoked`), `generation`, `created_at` | 客户访问密钥表。仅存 SHA-256 哈希；轮换时递增 `generation` 并替换 `key_hash`，旧会话因代次不匹配无法新建项目但保留既有项目读/写权限。 |
| `customer_sessions` | PK `id`; UK `credential_hash` | `subject_id`, `credential_hash`, `access_key_id`, `access_key_generation`, `revoked`, `created_at` | 访问主体会话表。兑换密钥或昵称试用后签发不可预测 32 字节 URL-safe Token，数据库仅存其哈希。 |

#### 配置项目、变更追溯与幂等表

| 表名 | 主键与唯一约束 | 关键字段 | 业务说明 |
| --- | --- | --- | --- |
| `projects` | PK `id`; IDX `subject_id` | `subject_id`, `name`, `content` (JSON), `version` (INT, 默认 1), `created_at`, `updated_at` | 配置项目聚合根。`content` 内含 `brief`、`bom`、`hard_constraints` 与 `current_quote_id`。所有写操作基于 `WHERE id = ? AND version = ?` 实现乐观锁更新。 |
| `configuration_changes` | PK `id`; UK `(project_id, version)` | `project_id`, `version`, `operation_id`, `step_id`, `changes` (JSON), `undo_of`, `created_at` | 字段级变更审计表。`changes` 以 JSON Pointer 风格路径记录每个变动字段的 `before`/`after` 及存在性标记；撤销产生新版本号并填写 `undo_of`。 |
| `operation_receipts` | PK `id`; UK `(subject_id, operation_id, step_id)` | `subject_id`, `project_id`, `operation_id`, `step_id`, `request_hash`, `status_code`, `response` (JSON), `created_at` | 幂等与故障恢复回执表。`request_hash` 为方法、路径、期望版本与规范化请求体的 SHA-256 摘要，长期保留供恢复查询（不受 7 天诊断清理影响）。 |

#### 报价与规则版本表

| 表名 | 主键与唯一约束 | 关键字段 | 业务说明 |
| --- | --- | --- | --- |
| `quotes` | PK `id`; IDX `project_id` | `project_id`, `project_version`, `rule_version`, `currency` (`CNY`), `total_fen`, `per_set_fen`, `input_snapshot` (JSON), `line_items` (JSON), `created_at` | 已保存报价历史表。金额全部以整数分存储；每次保存新增记录，不覆盖历史。 |
| `quote_rule_versions` | PK `version` | `version`, `rules` (JSON), `published_by` (FK `admin_accounts.id`), `published_at`, `source_version` | 不可变报价规则版本快照表。初始版本为 `simulated-v1`，回退版本在 `source_version` 中标明来源。 |
| `quote_rule_state` | PK `id` (固定为 1) | `current_version` (FK `quote_rule_versions.version`) | 全局唯一指针，指向当前生效的报价规则版本。 |
| `quote_rule_drafts` | PK `id` (固定为 1) | `rules` (JSON), `based_on_version`, `updated_at`, `preview_hash`, `previewed_at` | 管理员编辑中的规则草稿。发布前校验 `based_on_version == current_version` 且 `preview_hash` 与当前草稿和生效版本指纹一致。 |

#### AI 对话、管理支撑与脱敏诊断表

| 表名 | 主键与唯一约束 | 关键字段 | 业务说明 |
| --- | --- | --- | --- |
| `conversation_messages` | PK `id`; UK `(project_id, operation_id, step_id, role)` | `project_id`, `operation_id`, `step_id`, `role` (`user`/`assistant`), `content`, `created_at` | 客户可见对话历史，用于跨设备/重启恢复及向模型提供最近 12 条历史上下文。管理员接口不读取该表。 |
| `pending_chat_candidates` | PK/FK `project_id`; IDX `subject_id` | `project_id`, `subject_id`, `project_version`, `candidate` (JSON), `created_at` | 当 AI 提出包含推断阻塞字段的候选操作时暂存待确认操作；同一项目同时至多存在一条，项目版本变化即判为过期。 |
| `admin_diagnostics` | PK `id`; IDX `subject_id`, `project_id`, `created_at` | `operation_id`, `step_id`, `model_name`, `tool_name`, `step_status`, `project_version`, `round_number`, `elapsed_ms`, `error_code`, `created_at` | 白名单 AI 运行诊断表。仅记录结构化元数据，不包含任何客户自由文本、参数或响应原文；服务端启动与每 24 小时自动清理超过 7 天的记录。 |
| `admin_accounts` | PK `id`; UK `username` | `username`, `password_hash` (Argon2), `must_change_password` | 管理员账号表，首次启动由环境变量引导创建，首登强制修改密码。 |
| `admin_sessions` | PK `id`; UK `credential_hash` | `admin_id`, `credential_hash`, `expires_at` (12 小时有效), `revoked` | 管理员 Bearer 会话表。 |
| `trial_policy` | PK `id` (固定为 1) | `enabled` (BOOL) | 全局一次性试用模式开关，可在管理后台实时切换。 |

## 4. BOM 结构化数据与六类标准配件模型

`projects.content["bom"]` 保存当前配置项目的结构化配件清单，顶层字段为 `production_set_count`（正整数）与 `items`（配件条目列表）。每个条目拥有服务端生成的 UUID `entry_id`、`category`、`name`、`quantity_per_set`、`quantity_unit`、`specifications`、`unpriced_attributes`、`customer_unit_price`、`excluded_from_quote`，以及 AI 写入时记录的 `field_sources` 与 `assumed_fields`。

| 配件类别 (`category`) | 固定规格字段 (`specifications`) | 报价阻塞字段 | 允许的标准假设字段 |
| --- | --- | --- | --- |
| 卡牌 (`card`) | `size`, `material`, `finish` | `size`, `material` | `finish`（默认 `matte`） |
| 骰子 (`die`) | `face_count` (正整数), `size`, `material` | `face_count`, `size`, `material` | 无 |
| 木质配件 (`wooden_piece`) | `shape`, `size`, `color` | `shape`, `size` | `color`（默认 `natural`） |
| 游戏板 (`game_board`) | `size`, `thickness`, `fold_type` | `size`, `thickness`, `fold_type` | 无 |
| 包装盒 (`box`) | `size`, `box_type`, `material` | `size`, `box_type`, `material` | 无 |
| 规则书 (`rulebook`) | `size`, `page_count` (正整数), `binding` | `size`, `page_count`, `binding` | 无 |
| 其他配件 (`other`) | `size`, `description` | `customer_unit_price`（未排除时） | 无（支持客户明确排除并生成部分报价） |

关键数据不变量：
- 所有标准规格模型均启用 `ConfigDict(extra="forbid")`，拒绝未知固定字段；客户明确提出的额外工艺或备注存入 `unpriced_attributes`，不静默参与计价。
- 单位归一化仅处理语义无歧义的固定换算：`dozen`（一打）自动换算为 `quantity_per_set * 12` 与 `quantity_unit = "piece"`；六类标准配件只允许 `piece` 或 `dozen`。
- 同一类别允许存在多个独立 `entry_id` 条目（例如“主牌组”与“角色牌组”），更新操作只覆盖请求中明确传入的字段。

## 5. 一致性、安全与级联清理设计

1. **短事务与乐观版本控制**：每次有效写入（单个 BOM 变更、单次 AI 写工具、报价保存、方案应用或撤销）在一个短数据库事务内完成：原子校验 `Project.version == expected_version` 并递增版本、记录 `ConfigurationChange`、保存 `OperationReceipt` 及附加写入（如 `Quote`）。模型网络调用与用户等待均处于数据库事务之外。
2. **版本冲突与撤销机制**：过期 `expected_version` 触发 `HTTP 409 project_version_conflict`，服务端比对目标路径与后续版本的变更路径，返回 `current_version`、`current_values` 与 `conflict_fields`，由桌面客户端弹窗引导客户选择采用服务端版本、合并重试或重新应用。撤销变更（`POST /projects/{id}/changes/{version}/undo`）同样校验后续路径无重叠，并作为新的递增版本写入补偿记录。
3. **当前报价有效性判定**：只有当 `current_quote_id` 指向的记录属于该项目、其 `rule_version` 等于当前全局生效规则版本、其 `input_snapshot` 与当前 BOM 快照完全一致且不存在报价阻塞字段时，才视为“当前报价”；否则标记 `needs_recalculation: true`，原历史报价保留供随时对照。
4. **级联删除与封禁边界**：封禁访问主体仅修改 `subject_access.status = "banned"` 并吊销会话，完整保留其项目与审计回执；管理员执行单个项目删除或访问主体删除时，服务端在单事务内按外键顺序级联删除关联的 `admin_diagnostics`、`pending_chat_candidates`、`conversation_messages`、`quotes`、`configuration_changes`、`operation_receipts` 及主体授权记录。

## 相关文档

- [AI 应用架构与可验证接口说明](ai-and-api.md)
- [模拟报价规则 v1](quote-rule-v1.md)
- [部署与客户使用指南](deployment-and-packaging.md)
- [ADR 0003：确定性版本化报价引擎与方案生成机制](adr/0003-deterministic-versioned-quoting-and-options.md)
- [ADR 0004：客户端凭证保护、乐观版本控制与隐私安全诊断边界](adr/0004-client-security-versioning-and-privacy-boundary.md)
