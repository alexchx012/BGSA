import { useState } from "react";
import type { FormEvent } from "react";

import type {
  AccessKeyIssued,
  AdminDiagnostic,
  AdminProject,
  QuoteRulePreview,
  QuoteRuleState,
  AdminSubject,
  TrialPolicy,
} from "./api";
import {
  request,
  send,
} from "./api";
import "./styles.css";

type LoginResult = { access_token: string; must_change_password: boolean };
type View = "login" | "change-password" | "dashboard";

function App() {
  const [view, setView] = useState<View>("login");
  const [token, setToken] = useState<string | null>(null);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [trialEnabled, setTrialEnabled] = useState(false);
  const [subjects, setSubjects] = useState<AdminSubject[]>([]);
  const [projects, setProjects] = useState<AdminProject[]>([]);
  const [diagnostics, setDiagnostics] = useState<AdminDiagnostic[]>([]);
  const [quotaDrafts, setQuotaDrafts] = useState<Record<string, string>>({});
  const [quoteRules, setQuoteRules] = useState<QuoteRuleState | null>(null);
  const [ruleDraftText, setRuleDraftText] = useState("");
  const [rulePreview, setRulePreview] = useState<QuoteRulePreview | null>(null);
  const [ruleMessage, setRuleMessage] = useState("");
  const [oneTimeKey, setOneTimeKey] = useState<string | null>(null);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const currentRuleVersion = quoteRules?.current_version;

  async function loadDashboard(sessionToken: string) {
    const [policy, nextSubjects, nextProjects, nextDiagnostics, ruleState] = await Promise.all([
      request<TrialPolicy>("/admin/settings/trial", sessionToken),
      request<AdminSubject[]>("/admin/subjects", sessionToken),
      request<AdminProject[]>("/admin/projects", sessionToken),
      request<AdminDiagnostic[]>("/admin/diagnostics?limit=100", sessionToken),
      request<QuoteRuleState>("/admin/quote-rules", sessionToken),
    ]);
    setTrialEnabled(policy.enabled);
    setSubjects(nextSubjects);
    setProjects(nextProjects);
    setDiagnostics(nextDiagnostics);
    setQuoteRules(ruleState);
    setRuleDraftText(JSON.stringify(ruleState.draft_rules, null, 2));
    setQuotaDrafts(
      Object.fromEntries(
        nextSubjects.map((subject) => [subject.subject_id, `${subject.project_limit}`]),
      ),
    );
  }

  async function refreshQuoteRules(sessionToken: string) {
    const ruleState = await request<QuoteRuleState>("/admin/quote-rules", sessionToken);
    setQuoteRules(ruleState);
    setRuleDraftText(JSON.stringify(ruleState.draft_rules, null, 2));
  }

  function setSavedQuoteRuleDraft(draftRules: Record<string, unknown>, basedOnVersion: string) {
    setQuoteRules((current) => current ? {
      ...current,
      draft_rules: draftRules,
      draft_based_on_version: basedOnVersion,
    } : current);
    setRuleDraftText(JSON.stringify(draftRules, null, 2));
  }

  async function submitLogin(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setMessage("");
    try {
      const result = await send<LoginResult>("/admin/auth/session", "POST", "", {
        username,
        password,
      });
      setToken(result.access_token);
      if (result.must_change_password) {
        setView("change-password");
      } else {
        setPassword("");
        setView("dashboard");
        await loadDashboard(result.access_token);
      }
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "登录失败。");
    } finally {
      setBusy(false);
    }
  }

  async function submitPasswordChange(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!token) return;
    setBusy(true);
    setMessage("");
    try {
      await send<void>("/admin/auth/password", "POST", token, {
        current_password: password,
        new_password: newPassword,
      });
      setPassword("");
      setNewPassword("");
      setView("dashboard");
      await loadDashboard(token);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "密码修改失败。");
    } finally {
      setBusy(false);
    }
  }

  async function updateTrialPolicy(enabled: boolean) {
    if (!token) return;
    setBusy(true);
    try {
      const policy = await send<TrialPolicy>("/admin/settings/trial", "PUT", token, { enabled });
      setTrialEnabled(policy.enabled);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "试用政策更新失败。");
    } finally {
      setBusy(false);
    }
  }

  async function updateSubject(subjectId: string, changes: Partial<AdminSubject>) {
    if (!token) return;
    setBusy(true);
    try {
      const updated = await send<AdminSubject>(
        `/admin/subjects/${subjectId}`,
        "PATCH",
        token,
        changes,
      );
      setSubjects((current) => current.map((subject) =>
        subject.subject_id === subjectId ? updated : subject,
      ));
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "访问主体更新失败。");
    } finally {
      setBusy(false);
    }
  }

  async function deleteSubject(subjectId: string) {
    if (
      !token ||
      !window.confirm(
        "删除该访问主体会一并删除其项目、对话、报价、变更、操作回执和诊断记录。此操作不可恢复。继续吗？",
      )
    ) return;
    setBusy(true);
    setMessage("");
    try {
      await send<void>(`/admin/subjects/${subjectId}`, "DELETE", token);
      setSubjects((current) => current.filter((subject) => subject.subject_id !== subjectId));
      setProjects((current) => current.filter((project) => project.subject_id !== subjectId));
      setDiagnostics((current) => current.filter((item) => item.subject_id !== subjectId));
      setMessage("访问主体及其关联数据已按受控流程删除。");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "访问主体删除失败。");
    } finally {
      setBusy(false);
    }
  }

  async function deleteProject(projectId: string) {
    if (
      !token ||
      !window.confirm(
        "删除此项目会一并删除其对话、报价、变更、操作回执和诊断记录。此操作不可恢复。继续吗？",
      )
    ) return;
    setBusy(true);
    setMessage("");
    try {
      await send<void>(`/admin/projects/${projectId}`, "DELETE", token);
      setProjects((current) => current.filter((project) => project.project_id !== projectId));
      setDiagnostics((current) => current.filter((item) => item.project_id !== projectId));
      setMessage("配置项目及其关联数据已按受控流程删除。");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "配置项目删除失败。");
    } finally {
      setBusy(false);
    }
  }

  async function changeKey(subjectId: string, action: "issue" | "rotate") {
    if (!token) return;
    setBusy(true);
    setMessage("");
    try {
      const path = `/admin/subjects/${subjectId}/access-key${action === "rotate" ? "/rotate" : ""}`;
      const result = await send<AccessKeyIssued>(path, "POST", token);
      setOneTimeKey(result.access_key);
      setSubjects((current) => current.map((subject) => subject.subject_id === subjectId
        ? { ...subject, access_key: { key_id: result.key_id, status: result.status } }
        : subject,
      ));
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "密钥操作失败。");
    } finally {
      setBusy(false);
    }
  }

  async function updateKeyStatus(subjectId: string, status: "active" | "paused" | "revoked") {
    if (!token) return;
    setBusy(true);
    try {
      const accessKey = await send<NonNullable<AdminSubject["access_key"]>>(
        `/admin/subjects/${subjectId}/access-key`,
        "PATCH",
        token,
        { status },
      );
      setSubjects((current) => current.map((subject) => subject.subject_id === subjectId
        ? { ...subject, access_key: accessKey }
        : subject,
      ));
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "密钥状态更新失败。");
    } finally {
      setBusy(false);
    }
  }

  async function saveQuoteRuleDraft() {
    if (!token) return;
    setBusy(true);
    setRuleMessage("");
    setRulePreview(null);
    try {
      const rules = JSON.parse(ruleDraftText) as Record<string, unknown>;
      const saved = await send<{
        draft_rules: Record<string, unknown>;
        draft_based_on_version: string;
      }>("/admin/quote-rules/draft", "PUT", token, { rules });
      setSavedQuoteRuleDraft(saved.draft_rules, saved.draft_based_on_version);
      setRuleMessage("草稿已保存，尚未发布。");
    } catch (error) {
      setRuleMessage(error instanceof Error ? error.message : "报价规则草稿无效。");
    } finally {
      setBusy(false);
    }
  }

  async function previewQuoteRuleDraft() {
    if (!token) return;
    setBusy(true);
    setRuleMessage("");
    try {
      const rules = JSON.parse(ruleDraftText) as Record<string, unknown>;
      const saved = await send<{
        draft_rules: Record<string, unknown>;
        draft_based_on_version: string;
      }>("/admin/quote-rules/draft", "PUT", token, { rules });
      setSavedQuoteRuleDraft(saved.draft_rules, saved.draft_based_on_version);
      const preview = await send<QuoteRulePreview>(
        "/admin/quote-rules/preview",
        "POST",
        token,
        {},
      );
      setRulePreview(preview);
      setRuleMessage("示例差异已计算，当前生效规则未改变。");
    } catch (error) {
      setRuleMessage(error instanceof Error ? error.message : "无法预览报价规则。");
    } finally {
      setBusy(false);
    }
  }

  async function publishQuoteRuleDraft() {
    if (!token || !quoteRules || !rulePreview) return;
    if (rulePreview.current_version !== quoteRules.current_version) {
      setRuleMessage("当前规则版本已变化，请重新预览后再发布。");
      setRulePreview(null);
      return;
    }
    setBusy(true);
    setRuleMessage("");
    try {
      await send("/admin/quote-rules/publish", "POST", token, {});
      setRulePreview(null);
      setRuleMessage("已发布新的不可变规则版本。历史报价保持原版本。");
      await refreshQuoteRules(token);
    } catch (error) {
      setRuleMessage(error instanceof Error ? error.message : "规则发布失败。");
    } finally {
      setBusy(false);
    }
  }

  async function rollBackQuoteRules(version: string) {
    if (!token) return;
    setBusy(true);
    setRuleMessage("");
    try {
      await send(`/admin/quote-rules/versions/${version}/rollback`, "POST", token, {});
      setRulePreview(null);
      setRuleMessage(`已将 ${version} 的规则内容作为新版本发布。`);
      await refreshQuoteRules(token);
    } catch (error) {
      setRuleMessage(error instanceof Error ? error.message : "报价规则回退失败。");
    } finally {
      setBusy(false);
    }
  }

  function logOut() {
    setToken(null);
    setView("login");
    setOneTimeKey(null);
    setSubjects([]);
    setProjects([]);
    setDiagnostics([]);
    setQuoteRules(null);
    setRulePreview(null);
    setRuleMessage("");
  }

  if (view === "login") {
    return (
      <main className="auth-page">
        <section className="auth-card" aria-labelledby="login-title">
          <div className="brand-mark" aria-hidden="true">B</div>
          <p className="eyebrow">BGSA · 管理控制台</p>
          <h1 id="login-title">欢迎回来</h1>
          <p className="muted">使用管理员账号继续</p>
          <form onSubmit={submitLogin} className="form-stack">
            <label>
              管理员账号
              <input
                autoComplete="username"
                value={username}
                onChange={(event) => setUsername(event.target.value)}
                required
              />
            </label>
            <label>
              密码
              <input
                type="password"
                autoComplete="current-password"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                required
              />
            </label>
            {message && <p className="notice error" role="alert">{message}</p>}
            <button className="primary-button" disabled={busy} type="submit">
              {busy ? "正在登录…" : "登录"}
            </button>
          </form>
          <p className="security-note">管理员密码仅以安全哈希保存在服务端。</p>
        </section>
      </main>
    );
  }

  if (view === "change-password") {
    return (
      <main className="auth-page">
        <section className="auth-card" aria-labelledby="password-title">
          <div className="brand-mark" aria-hidden="true">B</div>
          <p className="eyebrow">账号安全</p>
          <h1 id="password-title">首次登录需要修改密码</h1>
          <p className="muted">请设置至少 12 个字符的新密码后继续。</p>
          <form onSubmit={submitPasswordChange} className="form-stack">
            <label>
              当前密码
              <input
                type="password"
                autoComplete="current-password"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                required
              />
            </label>
            <label>
              新密码
              <input
                type="password"
                autoComplete="new-password"
                minLength={12}
                value={newPassword}
                onChange={(event) => setNewPassword(event.target.value)}
                required
              />
            </label>
            {message && <p className="notice error" role="alert">{message}</p>}
            <button className="primary-button" disabled={busy} type="submit">
              {busy ? "正在保存…" : "保存新密码"}
            </button>
          </form>
        </section>
      </main>
    );
  }

  return (
    <main className="dashboard-shell">
      <aside className="sidebar">
        <div className="sidebar-brand"><span className="brand-mark small">B</span><span>BGSA</span></div>
        <p className="sidebar-caption">管理空间</p>
        <a className="nav-item active" href="#authorization">访问授权</a>
        <a className="nav-item" href="#projects">配置项目</a>
        <a className="nav-item" href="#diagnostics">AI 诊断</a>
        <a className="nav-item" href="#quote-rules">报价规则</a>
        <div className="sidebar-footer">
          <span className="status-dot" />安全会话已连接
          <button className="text-button" onClick={logOut} type="button">退出登录</button>
        </div>
      </aside>

      <section className="main-content">
        <header className="topbar">
          <div>
            <p className="eyebrow">管理控制台 / 访问授权</p>
            <h1>访问授权</h1>
          </div>
          <div className="admin-chip"><span className="avatar">AD</span><span>管理员</span></div>
        </header>

        {message && <p className="notice error" role="alert">{message}</p>}

        <section className="overview-grid" aria-label="概要">
          <article className="metric-card">
            <span>访问主体</span><strong>{subjects.length}</strong><small>已登记主体</small>
          </article>
          <article className="metric-card">
            <span>配置项目</span><strong>{projects.length}</strong><small>服务端项目概要</small>
          </article>
          <article className="policy-card">
            <div><span className="section-kicker">注册政策</span><h2>一次性试用模式</h2>
              <p>开启后，新访问主体可免密钥创建一个配置项目。</p></div>
            <label className="switch-label">
              <span>{trialEnabled ? "已开启" : "已关闭"}</span>
              <input
                aria-label="一次性试用模式"
                type="checkbox"
                checked={trialEnabled}
                disabled={busy}
                onChange={(event) => void updateTrialPolicy(event.target.checked)}
              />
            </label>
          </article>
        </section>

        <section className="panel" id="authorization">
          <div className="panel-heading">
            <div><p className="section-kicker">客户访问管理</p><h2>访问主体</h2></div>
            <span className="subtle-count">{subjects.length} 条记录</span>
          </div>
          <div className="table-wrap">
            <table>
              <thead><tr>
                <th>访问主体编号</th><th>项目额度</th><th>已创建项目</th><th>状态</th><th>客户访问密钥</th><th>操作</th>
              </tr></thead>
              <tbody>
                {subjects.map((subject) => <tr key={subject.subject_id}>
                  <td><span className="subject-id">{subject.subject_id}</span></td>
                  <td><div className="quota-control">
                    <input
                      aria-label={`${subject.subject_id} 项目额度`}
                      inputMode="numeric"
                      value={quotaDrafts[subject.subject_id] ?? `${subject.project_limit}`}
                      onChange={(event) => setQuotaDrafts((drafts) => ({
                        ...drafts,
                        [subject.subject_id]: event.target.value,
                      }))}
                    />
                    <button
                      className="small-button"
                      disabled={busy}
                      onClick={() => void updateSubject(subject.subject_id, {
                        project_limit: Number(quotaDrafts[subject.subject_id]),
                      })}
                      type="button"
                    >保存</button>
                  </div></td>
                  <td>{subject.projects_created}</td>
                  <td><span className={`pill ${subject.status}`}>
                    <span className="pill-dot" />{subject.status === "active" ? "正常" : "已封禁"}
                  </span></td>
                  <td>
                    {subject.access_key ? <span className={`pill key-${subject.access_key.status}`}>
                      {subject.access_key.status === "active" ? "有效" : subject.access_key.status === "paused" ? "已暂停" : "已撤销"}
                    </span> : <span className="muted">尚未发放</span>}
                  </td>
                  <td><div className="action-group">
                    {subject.access_key ? <>
                      <button className="link-button" disabled={busy} onClick={() => void changeKey(subject.subject_id, "rotate")} type="button">重新发放</button>
                      {subject.access_key.status === "active" && <button className="link-button" disabled={busy} onClick={() => void updateKeyStatus(subject.subject_id, "paused")} type="button">暂停</button>}
                      {subject.access_key.status === "paused" && <button className="link-button" disabled={busy} onClick={() => void updateKeyStatus(subject.subject_id, "active")} type="button">恢复</button>}
                      {subject.access_key.status !== "revoked" && <button className="link-button danger-link" disabled={busy} onClick={() => void updateKeyStatus(subject.subject_id, "revoked")} type="button">撤销</button>}
                    </> : <button className="link-button" disabled={busy} onClick={() => void changeKey(subject.subject_id, "issue")} type="button">发放密钥</button>}
                    <button className="link-button" disabled={busy} onClick={() => void updateSubject(subject.subject_id, {
                      status: subject.status === "active" ? "banned" : "active",
                    })} type="button">{subject.status === "active" ? "封禁" : "解除封禁"}</button>
                    <button className="link-button danger-link" disabled={busy} onClick={() => void deleteSubject(subject.subject_id)} type="button">删除主体</button>
                  </div></td>
                </tr>)}
                {subjects.length === 0 && <tr><td className="empty-state" colSpan={6}>暂时没有访问主体。</td></tr>}
              </tbody>
            </table>
          </div>
        </section>

        <section className="panel project-panel" id="projects">
          <div className="panel-heading">
            <div><p className="section-kicker">只读概要</p><h2>配置项目</h2></div>
            <span className="privacy-note">客户项目名称与配置内容不会显示在此列表中</span>
          </div>
          <div className="project-list">
            {projects.map((project) => <article className="project-row" key={project.project_id}>
              <div className="project-icon" aria-hidden="true">⌂</div>
              <div className="project-meta"><strong>{project.project_id}</strong><span>访问主体 {project.subject_id}</span></div>
              <div className="project-meta"><strong>{project.quote_status === "current" ? "当前报价" : project.quote_status === "outdated" ? "待重算报价" : "尚无报价"}</strong><span>
                {project.quote_total_fen === null ? "" : `${formatCurrency(project.quote_total_fen)} · ${project.quote_rule_version}`}
              </span></div>
              <span className="project-updated">更新于 {project.updated_at}</span>
              <button className="link-button danger-link" disabled={busy} onClick={() => void deleteProject(project.project_id)} type="button">删除此项目</button>
            </article>)}
            {projects.length === 0 && <p className="empty-state">还没有配置项目。</p>}
          </div>
        </section>
        <section className="panel" id="diagnostics">
          <div className="panel-heading">
            <div><p className="section-kicker">白名单诊断 · 在线保留七天</p><h2>AI 运行状态</h2></div>
            <span className="privacy-note">不显示对话、提示词、工具参数、模型响应或密钥</span>
          </div>
          <div className="table-wrap">
            <table>
              <thead><tr>
                <th>时间</th><th>访问主体 / 项目</th><th>操作 / 步骤</th><th>模型 / 工具</th>
                <th>轮次</th><th>状态</th><th>项目版本</th><th>耗时</th><th>标准错误码</th>
              </tr></thead>
              <tbody>
                {diagnostics.map((diagnostic) => <tr key={diagnostic.diagnostic_id}>
                  <td>{diagnostic.created_at}</td>
                  <td><span className="subject-id">{diagnostic.subject_id}</span><br />
                    <span className="subject-id">{diagnostic.project_id}</span></td>
                  <td><span className="subject-id">{diagnostic.operation_id}</span><br />
                    <span className="subject-id">{diagnostic.step_id}</span></td>
                  <td>{diagnostic.model_name}<br />{diagnostic.tool_name ?? "对话"}</td>
                  <td>{diagnostic.round_number}</td>
                  <td>{diagnostic.step_status}</td>
                  <td>{diagnostic.project_version ?? "—"}</td>
                  <td>{diagnostic.elapsed_ms} ms</td>
                  <td>{diagnostic.error_code ?? "—"}</td>
                </tr>)}
                {diagnostics.length === 0 && <tr><td className="empty-state" colSpan={9}>七天内没有诊断记录。</td></tr>}
              </tbody>
            </table>
          </div>
        </section>
        <section className="panel quote-rule-panel" id="quote-rules">
          <div className="panel-heading">
            <div><p className="section-kicker">模拟计价</p><h2>报价规则版本</h2></div>
            {quoteRules && <span className="subtle-count">当前生效规则 {quoteRules.current_version}</span>}
          </div>
          <div className="quote-rule-editor">
            <p className="muted">
              修改草稿不会改变客户报价。保存后先查看示例差异，再明确发布不可变版本。
            </p>
            <label className="rule-json-label" htmlFor="quote-rule-draft">
              报价规则草稿 JSON
            </label>
            <textarea
              id="quote-rule-draft"
              aria-label="报价规则草稿 JSON"
              className="rule-json-editor"
              spellCheck={false}
              value={ruleDraftText}
              onChange={(event) => {
                setRuleDraftText(event.target.value);
                setRulePreview(null);
              }}
            />
            <div className="action-group rule-actions">
              <button className="small-button" disabled={busy} onClick={() => void saveQuoteRuleDraft()} type="button">
                保存草稿
              </button>
              <button className="small-button" disabled={busy} onClick={() => void previewQuoteRuleDraft()} type="button">
                预览示例差异
              </button>
              <button className="primary-button compact-button" disabled={busy || !rulePreview} onClick={() => void publishQuoteRuleDraft()} type="button">
                发布新版本
              </button>
            </div>
            {ruleMessage && <p className="notice" role="status">{ruleMessage}</p>}
            {rulePreview && <div className="rule-preview" aria-label="报价规则预览结果">
              <h3>基于 {rulePreview.current_version} 的示例差异</h3>
              {rulePreview.previews.map((preview) => <p key={preview.example_index}>
                示例 {preview.example_index + 1} · 当前 {formatCurrency(preview.current_quote.total_fen)} · 草稿 {formatCurrency(preview.draft_quote.total_fen)} · 差额 {formatCurrency(preview.difference_fen, true)}
              </p>)}
            </div>}
            <div className="table-wrap">
              <table className="rule-version-table">
                <thead><tr><th>规则版本</th><th>发布时间</th><th>来源版本</th><th>操作</th></tr></thead>
                <tbody>
                  {(quoteRules?.versions ?? []).map((version) => <tr key={version.version}>
                    <td>{version.version}{version.version === currentRuleVersion ? " · 当前" : ""}</td>
                    <td>{version.published_at}</td>
                    <td>{version.source_version ?? "初始规则"}</td>
                    <td>{version.version !== currentRuleVersion && <button
                      className="link-button"
                      disabled={busy}
                      onClick={() => void rollBackQuoteRules(version.version)}
                      type="button"
                    >发布此版本内容作为新版本</button>}</td>
                  </tr>)}
                </tbody>
              </table>
            </div>
          </div>
        </section>
        <footer className="page-footer">BGSA 管理控制台 <span>·</span> 客户内容仅按授权边界处理</footer>
      </section>

      {oneTimeKey && <div className="modal-backdrop">
        <section className="key-modal" role="dialog" aria-modal="true" aria-labelledby="key-title">
          <div className="modal-icon" aria-hidden="true">✓</div>
          <p className="eyebrow">密钥已生成</p>
          <h2 id="key-title">请立即复制客户访问密钥</h2>
          <p className="muted">关闭后无法再次查看明文。密钥不会保存在浏览器中。</p>
          <code className="key-value">{oneTimeKey}</code>
          <button className="primary-button" onClick={() => setOneTimeKey(null)} type="button">
            关闭明文密钥
          </button>
        </section>
      </div>}
    </main>
  );
}

export default App;

function formatCurrency(amountFen: number, includeSign = false): string {
  const amount = (amountFen / 100).toLocaleString("zh-CN", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  const sign = includeSign && amountFen > 0 ? "+" : "";
  return `${sign}¥${amount}`;
}
