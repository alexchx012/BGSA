# 项目任务管理

## 管理平台

- 仓库为 [alexchx012/BGSA](https://github.com/alexchx012/BGSA)。
- GitHub Projects 的 [BGSA 私有开发看板](https://github.com/users/alexchx012/projects/3/views/1) 是日常任务管理和进度跟踪入口。使用 gh 时指定项目编号 3 和所有者 alexchx012。
- 可切换到 [需求池](https://github.com/users/alexchx012/projects/3/views/2)、[AI 待办](https://github.com/users/alexchx012/projects/3/views/3) 和 [人工待办](https://github.com/users/alexchx012/projects/3/views/4)。
- GitHub Issues 保存正式需求、缺陷、技术任务和规格说明。
- 使用 GitHub CLI（gh）操作任务和看板。
- PRs as a request surface: off

## 工作规则

- 查询开发任务时优先查看 Projects 的“开发看板”视图。
- 正式任务使用 Issue。BGSA 仓库中新建或更新的开放 Issue（`is:issue is:open`）会自动加入项目，新增项进入 Backlog，关闭后移至 Done。若未出现，先检查工作流和项目成员关系，避免重复建单。
- 需求池按 `needs-triage` 或 `needs-info` 筛选开放 Issue。未打标签的新任务可在开发看板的 Backlog 中查看。
- 避免为同一需求重复创建任务。
- 使用 Issue 编号关联需求、子任务和 Pull Request。
- 大型需求使用父 Issue 和子 Issue 进行拆分。
- 通过 Issue 依赖关系记录阻塞任务。

## 开发状态

- Backlog 表示尚未排期。
- Ready 表示已具备开发条件。
- In Progress 表示正在实施。
- In Review 表示等待审查或验收。
- Done 表示工作已结束。

## AI 执行规则

- 自主领取任务时优先选择 Ready 且具有 `ready-for-agent` 标签、没有未解决阻塞的任务。
- 同等条件下按照 Priority 从 P0 紧急、P1 高、P2 中到 P3 低的顺序处理。
- 开始实施后更新看板状态为 In Progress。
- 提交审查后移至 In Review。
- 满足验收条件后关闭 Issue 并同步看板。
- 遇到信息不足或需要人工决策时更新分流标签。
- 不将外部 PR 默认作为新的需求来源。
