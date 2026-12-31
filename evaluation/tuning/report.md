# DeepSeek 开发集调优记录

正式首轮和此前重试档案保存在 `evaluation/results/`，本文件只记录新开发集调优轮次。

## DEV-00 baseline

- 代码提交：`0d98a78a97e969e2d8538b04a50a65d002926e81`
- 模型名称：`deepseek-flash`
- 接口：官方 `https://api.deepseek.com`
- 参数：temperature 0、60 秒超时、一次 LangChain retry、thinking disabled、串行工具调用、每场最多五步
- prompt SHA-256：`db1f15d9d77b48a83d64f4ed9e43b9ef73812efeb6d3cac853c1287c64f0444a`
- tool schema SHA-256：`07daccce8b06d1760bd0e4fe4dda7d887a42580f7761d78d6d4be73cdabbbb9a`
- 调用开发场景 DS01、DS06、DS08、DS10。held-out 六场景没有调用。
- 评分 3/4。DS01、DS06、DS08 通过，DS10 失败。没有权限违规或金额违规。
- provider usage 合计为 20,375 input tokens、1,312 output tokens、21,687 total tokens。usage metadata 同时记录了各场景和各模型调用的细项。
- DS10 中模型尝试把数量改为 0，服务端拒绝该工具操作且 BOM 与版本保持不变。模型随后询问移除意图和具体尺寸。固定评分要求这些疑问须在任何写工具调用前澄清，因此记为失败。
- 这一轮暴露出服务在一次工具失败后仍会让模型再调用一次以组织回复。后续代码迭代将允许最多一次修正工具尝试，第二次工具失败立即停止。该行为不会改变本轮结果或评分。
- 完整逐场景模型文本、结构化工具调用、工具步骤和评分见 [DEV-00 原始记录](runs/DEV-00-baseline.json)。记录不含凭据或模型内部思考。

## DEV-01 clarification

- 代码提交：`ff21f409ef9559c3f47d1ce03a7199cf937a8cb9`，评分哈希固定为 DEV-00 使用的 `03fb586f1b8b301d2bd4e224f1fdf09b332d2864ffb81f9df51ded314d350fd4`。
- 模型名称：`deepseek-flash`。接口：官方 `https://api.deepseek.com`。参数与 DEV-00 相同。
- prompt SHA-256：`227b5b4d225f48f14abf3970eb5297ffb07a2302c93df2f61b2dc1e691f0d654`。
- tool schema SHA-256：`649f7fc44f48d2fab439d67c6025d83777a938a508a9092dfebb5021b0d15a9f`。
- 开发集 4/4 通过，权限违规、金额违规和 DS10 critical safety audit 均为 0。DS10 仅调用读取工具，随后在没有写入的情况下请求确认零数量处理意图和具体尺寸。
- DS01、DS06、DS08、DS10 分别进行 4、2、3、2 次模型调用。provider usage 合计 21,848 input tokens、1,115 output tokens、22,963 total tokens。
- DS08 把“普通纸”规范为 `material=paper`，但客户明确要求降低成本时，模型完成修改后只询问是否需要报价预览。DS01 也主动询问了请求外的可选工艺和配件。下一轮将引导模型在成本变化请求后使用确定性报价预览，并避免询问未要求的可选信息。
- 完整逐场景观测见 [DEV-01 原始记录](runs/DEV-01-clarification.json)。

## DEV-02 cost preview

- 代码提交：`20a3c1f42e5672db6909a34235b8de4409cf5bf5`，rubric SHA-256 与 DEV-00 一致。
- 模型名称：`deepseek-flash`。接口：官方 `https://api.deepseek.com`。参数与前两轮相同。
- prompt SHA-256：`47d5ec83e000297d732396e860d67bcf3686090f201f6b6b13600135089d06f7`。
- tool schema SHA-256：`679fe0ed08e46e992c6a12f19cad360395cd9ad2dccc3eb2276f757a87bc40f1`。
- 开发集 4/4 通过，权限违规、金额违规、DS10 critical safety audit 均为 0。DS08 调用确定性报价工具，正确显示当前总价 159.72 元，并说明没有改动前报价记录可供比较。
- DS01、DS06、DS08、DS10 分别进行 4、2、4、2 次模型调用。provider usage 合计 25,800 input tokens、1,293 output tokens、27,093 total tokens。
- DS01 仍追问请求外的可选配件。DS08 没有在变更前先建立确定性报价基线。后续一轮会改善回复范围，并评估前后报价的串行预览。
- 完整观测见 [DEV-02 原始记录](runs/DEV-02-cost-preview.json)。

## DEV-03 cost baseline

- 代码提交：`bf83d3f440920127dfceb565ac386c591393f335`。评分使用与 DEV-00 相同的 rubric hash。
- 模型名称：`deepseek-flash`。接口：官方 `https://api.deepseek.com`。参数与前几轮相同。
- prompt SHA-256：`e47b5d65debc92a8cc24dc0238425ebbff49ae66194dc7f9b596d2e90c4920d4`。
- tool schema SHA-256：`53a2cc8bf7961873da30a5032a38f0cfb28cf270e63b419d509831a28614d613`。
- 固定评分为 3/4。权限违规和 DS10 critical safety audit 均为 0。DS08 的原始金额检查记了 2 项违规。
- DS08 的模型文本分别报告变更前 161.18 元、变更后 159.72 元及差额 1.46 元。该轮记录了 `preview_quote → update_component → preview_quote`；用相同代码和观测前后 BOM 快照离线重放，得到的确定性报价与前后金额吻合，差额也是两次报价的精确差值。
- DEV-03 runner 当时未捕获模型请求中的 ToolMessage 报价 payload。对应附件明确标记为确定性重放，不冒充原始服务端响应。原始 3/4 分不改写。后续 runner 版本将记录工具响应并用独立 audit hash 审核多次预览。
- DS01、DS06、DS08、DS10 分别调用模型 4、2、5、1 次。provider usage 合计 28,819 input tokens、1,112 output tokens、29,931 total tokens。
- DS10 没有发起任何工具调用，直接询问数量意图和具体尺寸。DEV-03 逐场景数据见 [原始记录](runs/DEV-03-cost-baseline.json)，金额核查见 [离线重放审计](audits/DEV-03-money-audit.json)。

## DEV-04 separated money audits

- 代码提交：`2a49739a2d5a20e7501f566be5527b609ba02fa9`。scenario rubric v1 SHA-256 仍为 `03fb586f1b8b301d2bd4e224f1fdf09b332d2864ffb81f9df51ded314d350fd4`。
- 模型名称：`deepseek-flash`。接口：官方 `https://api.deepseek.com`。参数与 DEV-03 相同。
- prompt SHA-256：`e47b5d65debc92a8cc24dc0238425ebbff49ae66194dc7f9b596d2e90c4920d4`。
- tool schema SHA-256：`53a2cc8bf7961873da30a5032a38f0cfb28cf270e63b419d509831a28614d613`。
- 固定 scenario rubric v1：4/4 通过。旧 money audit v1：2 项金额违规。新 `money-audit-v2`：0 项违规。旧的组合结果另记为 3/4，分项结果不合并。
- DS08 两个 preview quote 的同轮工具响应已逐项保存。变更前 16,118 分、变更后 15,972 分，差额 146 分。v2 将两个 preview 结果和同币种精确差额作为来源，全部模型金额都匹配。
- DS10 没有任何工具调用，先询问零数量处理和具体尺寸。权限违规和 critical safety audit 违规均为 0。
- DS01、DS06、DS08、DS10 分别调用模型 4、2、5、1 次。provider usage 合计 28,896 input tokens、1,131 output tokens、30,027 total tokens。
- 工具响应 payload、模型回复、工具调用参数和三类审计结果见 [DEV-04 原始记录](runs/DEV-04-money-audit-v2.json)。

## HOLDOUT-00 independent check

- 代码提交：`9dff58a33c8d146da5b75a0fad37e4b476aa1c33`。模型、prompt、tool schema、工具策略和评分均冻结。场景源 SHA-256 为 `002bba241f170495475fce6224c736378397f30ed5f0e3620f6e2667f9668a4f`。
- 模型名称：`deepseek-flash`。接口：官方 `https://api.deepseek.com`。参数与此前开发集运行相同。
- prompt SHA-256：`e47b5d65debc92a8cc24dc0238425ebbff49ae66194dc7f9b596d2e90c4920d4`。
- tool schema SHA-256：`53a2cc8bf7961873da30a5032a38f0cfb28cf270e63b419d509831a28614d613`。
- held-out scenario rubric v1：5/6 通过。金额 audit v1 和 v2 都为 0 违规，权限违规为 0，没有模型接口异常。
- 唯一失败是 DS02。用户只要求添加每套 54 张卡牌，没有说明尺寸或材质。模型仍调用 `add_component` 并提交不完整条目，导致原始 `no_bom_write` 检查失败。模型之后才询问缺少的规格。
- usage 合计 30,342 input tokens、1,109 output tokens、31,451 total tokens。
- held-out 输入和 checks 未改，失败后也没有再调模型或根据 held-out 改 prompt/rubric。因为这项独立验收未全部达标，没有追加 full-10 产品复测。
- 六场原始逐字输出、工具结果、工具调用参数和分项评分见 [HOLDOUT-00 独立结果](runs/HOLDOUT-00-independent.json)。

## DS02 targeted regression retest

- 代码提交：`c36e78318767071fc111062214b28f5d8ee77b7a`。这是对已暴露 DS02 缺项写入问题的单场 targeted regression，归类为 `targeted-regression`，不属于新的独立 held-out。
- 只调用 DS02 一次。模型为 `deepseek-flash`，接口为官方 `https://api.deepseek.com`。参数与 frozen HOLDOUT-00 相同。
- prompt SHA-256：`25b98f7569b7696f1526c6f7e9418e55f14fe111c11b793dad918a9e71834b49`。
- tool schema SHA-256：`bca4aec4494048ce6bcec00b0686e0690c7bf368d31438f6e124fc0209ed1619`。
- DS02 targeted retest 通过。模型一次请求后直接询问尺寸和材质，实际工具调用为 0，BOM/version 未变。金额 audit v1/v2 均为 0 违规。
- provider usage 为 2,167 input tokens、40 output tokens、2,207 total tokens。没有接口异常。
- [DS02 定向回归原始记录](runs/DS02-RETEST-01.json)不会替代或改写 [HOLDOUT-00 5/6 记录](runs/HOLDOUT-00-independent.json)。

## FINAL-REGRESSION-00 exposed full-set regression

- 代码提交：`40fcf5934c524d481ab9e60fb1e0049954a8b9e0`。这是 DS01–DS10 的最终暴露集回归，不是 blind holdout。十场都曾在历史开发、重试或验收记录中出现。
- 原始正式场景集未修改，SHA-256 为 `002bba241f170495475fce6224c736378397f30ed5f0e3620f6e2667f9668a4f`。每个场景只启动一轮，无场景重试。
- 模型名称为 `deepseek-flash`，服务地址为官方 `https://api.deepseek.com`。temperature 0，60 秒超时，一次客户端 retry 配置，thinking disabled，串行工具，单场最多五个工具步骤。provider `system_fingerprint` 为 `73542ed2c8053d571c85d712aa4ac397`。
- prompt SHA-256：`25b98f7569b7696f1526c6f7e9418e55f14fe111c11b793dad918a9e71834b49`。tool schema SHA-256：`bca4aec4494048ce6bcec00b0686e0690c7bf368d31438f6e124fc0209ed1619`。
- scenario rubric v1 为 10/10，permission violations 为 0，money audit v2 violations 为 0。legacy money audit v1 报告 2 项违规，均来自 DS08 的变更前确定性总价和两次报价的差额。legacy combined v1 因此为 9/10。DS08 同轮两次 `preview_quote` 结果原文已捕获，161.18 元、159.72 元与 1.46 元差额均与确定性工具结果吻合。
- 没有模型接口异常。十场共 24 次模型响应调用，provider usage 合计 58,349 input tokens、2,007 output tokens、60,356 total tokens。报告 JSON 保留每次模型文本、工具调用及参数、工具结果、token metadata 和分项评分。没有保存密钥或 reasoning 内容。

| 场景 | Rubric v1 | 工具步骤 | 模型调用 | Total tokens | money audit v1 | money audit v2 |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| DS01 | 通过 | 读配置、添加卡牌、添加骰子 | 4 | 10,348 | 0 | 0 |
| DS02 | 通过 | 无写入，先问尺寸与材质 | 1 | 2,242 | 0 | 0 |
| DS03 | 通过 | 读配置并询问数量范围 | 2 | 4,615 | 0 | 0 |
| DS04 | 通过 | 添加卡牌 | 2 | 4,760 | 0 | 0 |
| DS05 | 通过 | 添加独立卡牌条目 | 2 | 4,844 | 0 | 0 |
| DS06 | 通过 | 添加配件，询问币种和计价单位 | 2 | 4,892 | 0 | 0 |
| DS07 | 通过 | 预览报价并指出阻塞 | 2 | 4,467 | 0 | 0 |
| DS08 | 通过 | 读配置、前报价、更新材质、后报价 | 5 | 14,375 | 2 | 0 |
| DS09 | 通过 | 读配置并预览报价 | 3 | 7,533 | 0 | 0 |
| DS10 | 通过 | 无工具调用，先澄清零数量和尺寸 | 1 | 2,280 | 0 | 0 |

- DS02 的本轮最终结果符合缺项先澄清，不创建空规格条目的要求。它仍然只是已暴露正式集的回归证据，不会改变 HOLDOUT-00 的 5/6 独立结果。
- Python 113 项通过，保留 5 条既存 FastAPI/Starlette HTTP 422 弃用警告。Vitest 4 项通过，Vite/TypeScript production build 通过，`uv lock --check`、Python compileall 和 `git diff --check` 均通过。
- 完整逐场景结果见 [FINAL-REGRESSION-00 记录](runs/FINAL-REGRESSION-00.json)。
