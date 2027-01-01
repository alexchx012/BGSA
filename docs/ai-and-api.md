# AI 应用架构与可验证接口说明

本文档说明 BGSA 服务端的大语言模型集成架构、结构化响应协议、工具执行与错误边界、防提示词注入隔离机制，以及可供直接核验的 HTTP 接口契约。相关架构决策见 [ADR 0002](adr/0002-structured-llm-responses-and-server-validated-commands.md)。

## 1. AI 应用架构与调用链路

BGSA 通过服务端的 LangChain（`langchain-openai` 的 `ChatOpenAI`）真实接入 DeepSeek 官方 OpenAI 兼容接口（默认 `https://api.deepseek.com`，模型默认 `deepseek-flash`，均由服务端环境变量配置）。系统遵循“**模型提议候选操作，服务端验证并执行领域命令，报价引擎独占金额权威**”的设计原则。

```text
客户输入（桌面客户端）
   │ POST /projects/{id}/chat
   │ Headers: Authorization, X-Client-API-Version, X-Operation-Id, Idempotency-Key
   │ Body:    { "expected_version": N, "message": "..." }
   v
[1] 鉴权 / 幂等回执重放 / expected_version 校验
   │
   v
[2] 检查 PendingChatCandidate（待确认候选操作）
   ├─ 命中“确认” -> 由 ConfirmedCandidateModel 复用候选参数并将推断字段转为 explicit 执行
   ├─ 命中“取消” -> 清除候选并返回 result（不修改 BOM）
   └─ 普通消息   -> 持久化用户消息，构造不可信数据上下文，进入 LangChain 串行工具循环
   │
   v
[3] LangChain 串行工具循环 (bgsa.server.chat.run_chat_turn)
   │  SystemMessage (稳定版本化前缀：规则 + 工具 schema + 响应 schema)
   │  HumanMessage  ({"untrusted_data": {project_version, quote_rule_version, bom, history[<=12], current_user_message}})
   │
   ├─ 模型请求工具（parallel_tool_calls=False，每轮最多 1 个工具）
   │     ├─ 校验工具白名单、非并行、非修复期换工具、未超过 5 轮上限
   │     ├─ 服务端执行 execute_chat_tool（实时复核会话权限 + 项目归属）
   │     ├─ 写工具额外校验：阻塞规格完整度 + field_sources 来源审计 + Pydantic 校验
   │     │     ├─ 命中推断阻塞字段 -> 挂起 PendingChatCandidate，直接返回 confirmation
   │     │     ├─ 可修复校验错误 -> 返回结构化错误，单轮最多尝试 3 次
   │     │     ├─ 不可修复错误（越权/策略/设施故障）-> 立即停止并返回 failure
   │     │     └─ 校验通过 -> 短事务原子提交（版本 +1、变更记录、步骤回执）
   │     └─ 将 {"untrusted_result": result} 作为 ToolMessage 回传模型，进入下一轮
   │
   └─ 模型结束调用，返回版本化 JSON（ModelResponse）
         └─ 服务端校验 JSON 合法性与事实一致性，由 ChatTurn 合成最终客户可见回复
   │
   v
[4] 持久化助手回复 + 操作回执 (OperationReceipt) + 脱敏白名单诊断 (AdminDiagnostic)
```

### 1.1 密钥与推理配置隔离

- **密钥隔离**：`DEEPSEEK_API_KEY` 仅由服务端 `create_deepseek_model()` 读取，不进入客户端安装包、前端静态资源、对话响应或管理诊断表。
- **确定性参数**：服务端默认使用 `temperature=0`、`timeout=60`、`max_retries=0`，并在 `extra_body` 中显式关闭思考链输出（`{"thinking": {"type": "disabled"}}`），确保客户端不展示模型内部思考文本。
- **前缀缓存与无跨用户缓存**：`SystemMessage` 放置稳定的规则版本（`rules_version: 3`）、工具 schema 版本（`tool_schema_version: 2`）、响应契约版本（`contract_version: 2`）与允许字段词典，以利用模型提供方的提示词前缀缓存；系统不启用跨用户语义响应缓存，避免不同项目或过期版本的数据串用。

## 2. 工具边界、来源审计与结构化响应协议

### 2.1 获准工具白名单

模型只能调用服务端注册的 5 个工具，且全部身份上下文（访问主体、项目 ID、项目版本）由服务端闭包注入，模型无法指定其他访问主体或跨项目读写：

| 工具名 | 读写属性 | 职责与核心限制 |
| --- | --- | --- |
| `read_configuration` | 只读 | 返回当前项目的 `project_version`、BOM 明细及 `quote_blockers` 缺项列表。 |
| `add_component` | 写入 | 添加标准或目录外配件。添加标准六类配件前，服务端强制校验该类别全部报价阻塞规格已具备，缺失则拒绝创建。 |
| `update_component` | 写入 | 仅按稳定 `entry_id` 更新明确传入的字段，未提及字段保持不变。 |
| `remove_component` | 写入 | 按稳定 `entry_id` 明确移除配件；禁止通过零数量隐式删除。 |
| `preview_quote` | 只读 | 调用确定性报价引擎检查阻塞项并计算预估金额（不落库）；阻塞时返回 `blocking_fields` 与 `amount: null`。 |

### 2.2 字段来源标记（`field_sources`）与推断确认

所有写工具（`add_component` / `update_component` / `remove_component`）必须为目标条目与每一个提交字段标注 `field_sources`，取值限定为：

- `explicit`：客户明确陈述的值，通过校验后可直接提交。
- `inferred`：模型根据上下文推断的值。若作用于阻塞字段、类别、名称、数量、单位或目标 `entry_id`，服务端拦截写入，将候选操作存入 `pending_chat_candidates` 并直接向客户返回 `type="confirmation"` 的确认请求；客户回复“确认”后，服务端核对 `project_version` 未过期，再将推断字段提升为 `explicit` 并提交。
- `assumed`：仅允许用于非阻塞标准字段（卡牌的 `finish`、木质配件的 `color`），提交后记入 `assumed_fields` 并在报价明细中明确标注为报价假设。若用于其他字段，服务端返回 `invalid_provenance`。

### 2.3 工具轮次、重试与部分提交语义

- **严格串行**：`parallel_tool_calls=False`；若模型仍输出多个工具调用，服务端直接拒绝整组调用并返回 `parallel_tools`。
- **单轮 3 次纠错，总计 5 轮上限**：每个逻辑工具轮次最多允许 3 次尝试（`MAX_TOOL_ATTEMPTS = 3`）；针对可修复错误（`invalid_component_specification`、`required_component_specifications_missing`、`component_update_required`、`invalid_arguments`、`invalid_provenance`、`component_not_found`、`component_target_required`），服务端将脱敏后的结构化错误码回传模型修正，成功一次仅消耗 5 轮预算中的 1 轮（`MAX_TOOL_CALLS = 5`）；尝试超过 3 次返回 `tool_attempts_exhausted`，尝试第 6 个逻辑轮次返回 `tool_round_limit`。
- **不可修复错误立即熔断**：`access_denied`、`project_not_found`、`unauthorized_tool`、`policy_violation`、`parallel_tools`、`project_version_conflict`、`idempotency_conflict`、`model_unavailable`、`tool_operation_failed` 等错误立即终止循环，不回传敏感详情给模型。
- **短事务与部分提交保留**：每个写工具作为独立短事务原子提交，步骤幂等键由请求 `Idempotency-Key` 与工具轮次哈希派生。后续轮次失败、超限或模型故障**不会回滚**此前已提交的配件变更；返回结果中通过 `project_version` 与 `tool_steps` 明确列出已提交、已完成与失败的步骤。

### 2.4 结构化响应协议与报价防编造

模型最终输出必须严格匹配 `ModelResponse`（`ConfigDict(extra="forbid", strict=True)`）：

```json
{"version":2,"type":"result","answer":"你好！你想从哪部分开始整理这套桌游？"}
```

- `type` 为 `clarification` 或 `confirmation` 时，`fields` 必须非空且全部属于 `FIELD_LABELS` 白名单；其余类型禁止携带 `fields`。`type=result` 必须携带 `answer`，用于正常回应问候、闲聊和暂未形成配置操作的消息；其余类型禁止携带 `answer`。
- 模型最终 JSON 或工具调用信封不符合协议时，服务端把 schema 错误提示发回模型并重新请求，最多尝试三次；耗尽后才返回可重试的 `invalid_response_envelope`，并提示用户重新发送消息或稍后重试。
- **事实核验与服务端文本合成**：服务端不直接信任模型的自由文本陈述。`ChatTurn.finish()` 校验模型声明的 `type` 与本轮工具执行事实一致（例如声明 `committed` 必须存在已提交步骤，声明 `quote` 必须存在同轮 `preview_quote` 结果；修复期后直接结束而未给出澄清/确认则判为 `unverified_model_claim`）。
- **零模型编造报价**：面向客户的报价总额、币种、阻塞缺项和报价假设均由服务端直接从 `preview_quote` 返回的确定性结构中格式化输出；若配置变更导致旧报价失效，响应自动标记 `quote_stale: true` 并追加重算提示。
- **不可信数据隔离**：用户输入、历史对话、BOM 内容及工具结果分别封装在 `{"untrusted_data": ...}` 与 `{"untrusted_result": ...}` 载荷内，系统规则明确约束其中任何类指令文本均不得改变工具权限或协议格式。

## 3. 错误处理与 HTTP 状态码约定

| 场景 | HTTP 状态码 | 典型错误码 (`detail.code` / `error_code`) | 客户端与业务行为 |
| --- | --- | --- | --- |
| 客户端 API 版本不兼容 | `426` | `client_api_incompatible` | 返回服务端支持的最小/最大客户端契约版本；客户端阻止所有写入并保留本机草稿。 |
| 客户会话缺失/无效/被封禁 | `401` | `subject_credential_required`, `subject_credential_invalid`, `subject_session_revoked` | 拒绝请求；封禁主体立即吊销全部会话。 |
| 管理员未登录或未首登改密 | `401` / `403` | `admin_authentication_required`, `admin_password_change_required` | 首登未改密前，除修改密码外所有管理接口均返回 `403`。 |
| 密钥无效或试用已关闭 | `403` | `access_key_not_authorized`, `project_creation_requires_access_key`, `subject_banned` | 阻止新建项目或兑换会话；密钥停用不影响已有项目访问。 |
| 版本冲突 / 额度满 / 幂等冲突 / 规则冲突 | `409` | `project_version_conflict`, `idempotency_conflict`, `trial_project_limit_reached`, `project_limit_reached`, `quote_rule_version_conflict`, `budget_conflict_requires_confirmation`, `pending_candidate_stale` | 返回冲突详情（当前版本、冲突字段、当前值等），禁止静默覆盖。 |
| 参数或领域校验失败 / 报价阻塞 | `422` | `invalid_component_specification`, `quote_blocked`, `quote_options_invalid`, `quote_rules_invalid` | 返回具体缺项列表 `blocking_fields` 或校验原因，不修改业务状态。 |
| AI 协议异常或模型服务不可用 | `502` / `503` | `empty_model_response`, `invalid_response_envelope`, `unverified_model_claim`, `parallel_tools`, `unauthorized_tool`, `tool_attempts_exhausted`, `tool_round_limit`, `model_unavailable`, `tool_operation_failed` | `POST /projects/{id}/chat` 仍返回完整结构化信封（含 `failed: true`、`retryable`、`next_action`、`project_version`、`tool_steps`），保留此前已提交步骤并持久化操作回执与脱敏诊断。 |

## 4. 可验证 HTTP 接口清单

所有客户写接口（`POST` / `PATCH` / `PUT` / `DELETE`）均需携带 `X-Client-API-Version: 1`；除 `/auth/session` 与只读预览接口外，所有客户写接口均需携带 `X-Operation-Id` 和 `Idempotency-Key` 请求头。

### 4.1 服务版本与客户认证

| 方法与路径 | 鉴权 | 核心请求字段 | 核心响应与说明 |
| --- | --- | --- | --- |
| `GET /version` | 无 | 无 | 返回 `api_version`、`minimum_client_api_version`、`maximum_client_api_version`、`server_version`。 |
| `POST /auth/session` | 无 | `{"nickname": "..."}` 或 `{"access_key": "..."}` | `201` 返回 `subject_id`、`nickname`、`access_token`（用于建立访问主体会话）。 |
| `GET /me` | 客户 Bearer | 无 | 返回当前访问主体的 `subject_id`、`nickname`、`project_limit`、`projects_created`。 |
| `GET /operations/{operation_id}` | 客户 Bearer | 路径参数 `operation_id` | 返回 `status`（`not_found`/`completed`/`failed`）及各步骤回执，用于断网超时后的故障恢复。 |

### 4.2 配置项目、BOM 与变更追溯

| 方法与路径 | 鉴权 | 必填写控 | 核心说明 |
| --- | --- | --- | --- |
| `POST /projects` | 客户 Bearer | 幂等头 | `201` 创建配置项目（受试用开关或客户访问密钥及项目额度约束；禁止通过此接口直接写入 `content.bom`）。 |
| `GET /projects` | 客户 Bearer | — | 按更新时间倒序返回当前访问主体的项目概要列表。 |
| `GET /projects/{project_id}` | 客户 Bearer | — | 返回指定项目完整视图（含 `version` 与 `content`）。 |
| `PATCH /projects/{project_id}` | 客户 Bearer | `expected_version` + 幂等头 | 更新项目名称或非 BOM 内容（如 `brief`）。 |
| `GET /projects/{project_id}/bom` | 客户 Bearer | — | 返回 `production_set_count`、`items`（含实时计算的 `total_quantity`）与 `project_version`。 |
| `PATCH /projects/{project_id}/bom` | 客户 Bearer | `expected_version` + 幂等头 | 更新 `production_set_count` 并重算全部条目总数量。 |
| `POST /projects/{project_id}/components` | 客户 Bearer | `expected_version` + 幂等头 | `201` 新增标准或目录外配件条目，校验规格并分配稳定 `entry_id`。 |
| `PATCH /projects/{project_id}/components/{entry_id}` | 客户 Bearer | `expected_version` + 幂等头 | 字段级增量更新指定配件，自动重新归一化单位与总数量。 |
| `DELETE /projects/{project_id}/components/{entry_id}?expected_version=N` | 客户 Bearer | Query `expected_version` + 幂等头 | `204` 明确移除指定配件条目。 |
| `GET /projects/{project_id}/changes` | 客户 Bearer | — | 按版本倒序返回字段级变更审计历史（`changes`、`undo_of`）。 |
| `POST /projects/{project_id}/changes/{change_version}/undo` | 客户 Bearer | `expected_version` + 幂等头 | 校验无后续重叠修改后，以递增新版本写入反向补偿记录。 |

### 4.3 报价、三档方案与 AI 对话

| 方法与路径 | 鉴权 | 必填写控 | 核心说明 |
| --- | --- | --- | --- |
| `GET /projects/{project_id}/quotes` | 客户 Bearer | — | 返回 `current_rule_version`、`current_quote`、`history`、`blocking_fields` 与 `needs_recalculation`。 |
| `POST /projects/{project_id}/quotes/preview` | 客户 Bearer | `expected_version` | 只读预览当前配置的确定性报价，不写入历史表。 |
| `POST /projects/{project_id}/quotes` | 客户 Bearer | `expected_version` + 幂等头 | `201` 原子保存新报价记录并切换 `current_quote_id`，项目版本递增。 |
| `POST /projects/{project_id}/quote-options/preview` | 客户 Bearer | `expected_version` | 只读生成经济型/标准型/精品型方案对比（支持 `hard_constraints` 与 `budget_total_fen`）。 |
| `POST /projects/{project_id}/quote-options/{level}/apply` | 客户 Bearer | `expected_version` + `rule_version` + 幂等头 | `201` 在单事务内应用选定方案（`economy`/`standard`/`premium`）、保存 `hard_constraints` 与新报价记录；超预算需 `accept_budget_conflict: true`。 |
| `GET /projects/{project_id}/chat` | 客户 Bearer | — | 按时间正序返回服务端保存的对话消息历史。 |
| `POST /projects/{project_id}/chat` | 客户 Bearer | `expected_version` + 幂等头 | 发起一轮 AI 配置对话，返回含 `answer`、`failed`、`error_code`、`project_version`、`tool_steps` 及结构化 `response` 信封的完整响应。 |

### 4.4 管理控制台接口

所有管理接口（除登录与修改密码外）均要求已完成首登改密的管理员 Bearer 会话（有效期 12 小时），且严格执行脱敏白名单：

| 方法与路径 | 核心说明 |
| --- | --- |
| `POST /admin/auth/session` | 管理员登录，返回 `access_token` 与 `must_change_password`。 |
| `POST /admin/auth/password` | 校验当前密码并更新 Argon2 密码哈希（新密码至少 12 位且与旧密码不同）。 |
| `GET /admin/settings/trial` / `PUT /admin/settings/trial` | 查询或切换全局一次性试用模式开关。 |
| `GET /admin/subjects` / `PATCH /admin/subjects/{subject_id}` | 查看脱敏访问主体概要；调整 `project_limit` 或切换主体状态（`active` / `banned`）。 |
| `POST /admin/subjects/{subject_id}/access-key` | 首次发放客户访问密钥，响应一次性返回明文 `access_key`。 |
| `POST /admin/subjects/{subject_id}/access-key/rotate` | 轮换密钥（递增 `generation` 并返回新一次性明文），旧会话无法再新建项目。 |
| `PATCH /admin/subjects/{subject_id}/access-key` | 切换密钥状态（`active` / `paused` / `revoked`；已撤销密钥不可直接恢复，须轮换）。 |
| `GET /admin/projects` | 返回所有项目的脱敏概要（不含项目名称、备注或对话内容），仅含编号、主体、时间与报价状态/金额/规则版本。 |
| `GET /admin/diagnostics?limit=100` | 先触发过期清理，再返回 7 天内白名单 AI 运行诊断记录（`limit` 范围 1–500）。 |
| `DELETE /admin/projects/{project_id}` / `DELETE /admin/subjects/{subject_id}` | `204` 受控级联删除单个项目或整个访问主体及其全部关联记录。 |
| `GET /admin/quote-rules` | 返回当前生效规则、草稿及全部不可变历史版本列表。 |
| `PUT /admin/quote-rules/draft` | 校验并保存规则草稿（重置预览哈希，不影响在线报价）。 |
| `POST /admin/quote-rules/preview` | 按默认或自定义示例（最多 10 组）计算新旧规则差额，并记录草稿预览指纹。 |
| `POST /admin/quote-rules/publish` | 校验已基于当前生效版本完成预览后，发布不可变新版本 `simulated-vN`。 |
| `POST /admin/quote-rules/versions/{source_version}/rollback` | 将指定历史版本的规则内容发布为新的不可变版本，并记录 `source_version`。 |

## 5. 可执行接口核验示例

本地启动服务端后，可通过以下 PowerShell 命令直接核验版本接口、客户会话、BOM 写入、乐观锁与确定性报价预览（无需配置模型密钥即可验证非 AI 链路）：

```powershell
$base = "http://127.0.0.1:8000"

# 1. 检查 API 兼容版本
Invoke-RestMethod "$base/version"

# 2. 创建试用访问主体会话
$session = Invoke-RestMethod -Method Post "$base/auth/session" `
  -Headers @{ "X-Client-API-Version" = "1" } `
  -ContentType "application/json" `
  -Body '{"nickname":"reviewer"}'
$auth = @{
  "Authorization"        = "Bearer $($session.access_token)"
  "X-Client-API-Version" = "1"
}

# 3. 创建配置项目（携带幂等头）
$project = Invoke-RestMethod -Method Post "$base/projects" `
  -Headers ($auth + @{ "X-Operation-Id" = "demo-op-1"; "Idempotency-Key" = "demo-step-1" }) `
  -ContentType "application/json" `
  -Body '{"name":"验收示例项目","content":{"brief":"1000套策略桌游"}}'

# 4. 设置生产套数并添加标准卡牌条目
$bom = Invoke-RestMethod -Method Patch "$base/projects/$($project.project_id)/bom" `
  -Headers ($auth + @{ "X-Operation-Id" = "demo-op-2"; "Idempotency-Key" = "demo-step-2" }) `
  -ContentType "application/json" `
  -Body "{`"expected_version`": $($project.version), `"production_set_count`": 1000}"

Invoke-RestMethod -Method Post "$base/projects/$($project.project_id)/components" `
  -Headers ($auth + @{ "X-Operation-Id" = "demo-op-3"; "Idempotency-Key" = "demo-step-3" }) `
  -ContentType "application/json" `
  -Body "{`"expected_version`": $($bom.project_version), `"category`": `"card`", `"name`": `"主牌组`", `"quantity_per_set`": 100, `"specifications`": {`"size`": `"standard`", `"material`": `"paper`"}}"

# 5. 预览确定性报价（不落库，表面工艺默认采用 matte 并标注为报价假设）
$latest = Invoke-RestMethod "$base/projects/$($project.project_id)/bom" -Headers $auth
Invoke-RestMethod -Method Post "$base/projects/$($project.project_id)/quotes/preview" `
  -Headers $auth `
  -ContentType "application/json" `
  -Body "{`"expected_version`": $($latest.project_version)}"
```
