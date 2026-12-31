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
