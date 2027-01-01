import { useEffect, useState } from "react";
import type { FormEvent } from "react";

import type {
  AccessKeyIssued,
  AdminDiagnostic,
  AdminProject,
  AdminSubject,
  QuoteRulePreview,
  QuoteRuleState,
  TrialPolicy,
} from "./api";
import { request, send } from "./api";
import "./styles.css";

type LoginResult = { access_token: string; must_change_password: boolean };
type View = "login" | "change-password" | "dashboard";
type SectionId = "authorization" | "projects" | "diagnostics" | "quote-rules";
type NoticeState = { tone: "info" | "success" | "error"; text: string } | null;

const NAV_SECTIONS: ReadonlyArray<{ id: SectionId; label: string }> = [
  { id: "authorization", label: "访问授权" },
  { id: "projects", label: "配置项目" },
  { id: "diagnostics", label: "AI 诊断" },
  { id: "quote-rules", label: "报价规则" },
];

/** Renders the BGSA administrator console across login, password update, and operations ledger views. */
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
  const [ruleNotice, setRuleNotice] = useState<NoticeState>(null);
  const [oneTimeKey, setOneTimeKey] = useState<string | null>(null);
  const [keyCopied, setKeyCopied] = useState(false);
  const [notice, setNotice] = useState<NoticeState>(null);
  const [activeSection, setActiveSection] = useState<SectionId>("authorization");
  const [busy, setBusy] = useState(false);
  const currentRuleVersion = quoteRules?.current_version;

  useEffect(() => {
    if (view !== "dashboard") return;
    function syncActiveSection() {
      let current: SectionId = "authorization";
      for (const section of NAV_SECTIONS) {
        const element = document.getElementById(section.id);
        if (!element) continue;
        if (element.getBoundingClientRect().top <= 120) {
          current = section.id;
        }
      }
      setActiveSection(current);
    }
    window.addEventListener("scroll", syncActiveSection, { passive: true });
    return () => window.removeEventListener("scroll", syncActiveSection);
  }, [view]);

  /** Loads all dashboard collections and synchronizes local quota and rule drafts. */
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

  /** Reloads all dashboard data on explicit operator request. */
  async function refreshDashboard() {
    if (!token) return;
    setBusy(true);
    setNotice(null);
    try {
      await loadDashboard(token);
    } catch (error) {
      setNotice({
        tone: "error",
        text: error instanceof Error ? error.message : "刷新失败。",
      });
    } finally {
      setBusy(false);
    }
  }

  /** Fetches the latest quote rule state and refreshes the draft editor text. */
  async function refreshQuoteRules(sessionToken: string) {
    const ruleState = await request<QuoteRuleState>("/admin/quote-rules", sessionToken);
    setQuoteRules(ruleState);
    setRuleDraftText(JSON.stringify(ruleState.draft_rules, null, 2));
  }

  /** Updates cached quote rule draft fields without reloading unrelated panels. */
  function setSavedQuoteRuleDraft(draftRules: Record<string, unknown>, basedOnVersion: string) {
    setQuoteRules((current) => (current ? {
      ...current,
      draft_rules: draftRules,
      draft_based_on_version: basedOnVersion,
    } : current));
    setRuleDraftText(JSON.stringify(draftRules, null, 2));
  }

  /** Authenticates the administrator and routes to password change or dashboard. */
  async function submitLogin(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setNotice(null);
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
      setNotice({
        tone: "error",
        text: error instanceof Error ? error.message : "登录失败。",
      });
    } finally {
      setBusy(false);
    }
  }

  /** Submits the mandatory initial password update and opens the dashboard. */
  async function submitPasswordChange(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!token) return;
    setBusy(true);
    setNotice(null);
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
      setNotice({
        tone: "error",
        text: error instanceof Error ? error.message : "密码修改失败。",
      });
    } finally {
      setBusy(false);
    }
  }

  /** Persists the global one-time trial mode setting. */
  async function updateTrialPolicy(enabled: boolean) {
    if (!token) return;
    setBusy(true);
    setNotice(null);
    try {
      const policy = await send<TrialPolicy>("/admin/settings/trial", "PUT", token, { enabled });
      setTrialEnabled(policy.enabled);
    } catch (error) {
      setNotice({
        tone: "error",
        text: error instanceof Error ? error.message : "试用政策更新失败。",
      });
    } finally {
      setBusy(false);
    }
  }

  /** Updates a single subject row in place without overwriting other local drafts. */
  async function updateSubject(subjectId: string, changes: Partial<AdminSubject>) {
    if (!token) return;
    setBusy(true);
    setNotice(null);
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
      setNotice({
        tone: "error",
        text: error instanceof Error ? error.message : "访问主体更新失败。",
      });
    } finally {
      setBusy(false);
    }
  }

  /** Confirms and deletes an access subject along with its associated records. */
  async function deleteSubject(subjectId: string) {
    if (
      !token ||
      !window.confirm(
        "删除该访问主体会一并删除其项目、对话、报价、变更、操作回执和诊断记录。此操作不可恢复。继续吗？",
      )
    ) return;
    setBusy(true);
    setNotice(null);
    try {
      await send<void>(`/admin/subjects/${subjectId}`, "DELETE", token);
      setSubjects((current) => current.filter((subject) => subject.subject_id !== subjectId));
      setProjects((current) => current.filter((project) => project.subject_id !== subjectId));
      setDiagnostics((current) => current.filter((item) => item.subject_id !== subjectId));
      setNotice({ tone: "success", text: `已删除主体 ${subjectId}` });
    } catch (error) {
      setNotice({
        tone: "error",
        text: error instanceof Error ? error.message : "访问主体删除失败。",
      });
    } finally {
      setBusy(false);
    }
  }

  /** Confirms and deletes a single project along with its associated records. */
  async function deleteProject(projectId: string) {
    if (
      !token ||
      !window.confirm(
        "删除此项目会一并删除其对话、报价、变更、操作回执和诊断记录。此操作不可恢复。继续吗？",
      )
    ) return;
    setBusy(true);
    setNotice(null);
    try {
      await send<void>(`/admin/projects/${projectId}`, "DELETE", token);
      setProjects((current) => current.filter((project) => project.project_id !== projectId));
      setDiagnostics((current) => current.filter((item) => item.project_id !== projectId));
      setNotice({ tone: "success", text: `已删除项目 ${projectId}` });
    } catch (error) {
      setNotice({
        tone: "error",
        text: error instanceof Error ? error.message : "配置项目删除失败。",
      });
    } finally {
      setBusy(false);
    }
  }

  /** Issues or rotates a subject access key and displays the plaintext once in memory. */
  async function changeKey(subjectId: string, action: "issue" | "rotate") {
    if (!token) return;
    setBusy(true);
    setNotice(null);
    try {
      const path = `/admin/subjects/${subjectId}/access-key${action === "rotate" ? "/rotate" : ""}`;
      const result = await send<AccessKeyIssued>(path, "POST", token);
      setOneTimeKey(result.access_key);
      setKeyCopied(false);
      setSubjects((current) => current.map((subject) => (subject.subject_id === subjectId
        ? { ...subject, access_key: { key_id: result.key_id, status: result.status } }
        : subject)));
    } catch (error) {
      setNotice({
        tone: "error",
        text: error instanceof Error ? error.message : "密钥操作失败。",
      });
    } finally {
      setBusy(false);
    }
  }

  /** Updates the lifecycle status of a subject's existing access key in place. */
  async function updateKeyStatus(subjectId: string, status: "active" | "paused" | "revoked") {
    if (!token) return;
    setBusy(true);
    setNotice(null);
    try {
      const accessKey = await send<NonNullable<AdminSubject["access_key"]>>(
        `/admin/subjects/${subjectId}/access-key`,
        "PATCH",
        token,
        { status },
      );
      setSubjects((current) => current.map((subject) => (subject.subject_id === subjectId
        ? { ...subject, access_key: accessKey }
        : subject)));
    } catch (error) {
      setNotice({
        tone: "error",
        text: error instanceof Error ? error.message : "密钥状态更新失败。",
      });
    } finally {
      setBusy(false);
    }
  }

  /** Saves the edited quote rule JSON draft without affecting live customer pricing. */
  async function saveQuoteRuleDraft() {
    if (!token) return;
    setBusy(true);
    setRuleNotice(null);
    setRulePreview(null);
    try {
      const rules = JSON.parse(ruleDraftText) as Record<string, unknown>;
      const saved = await send<{
        draft_rules: Record<string, unknown>;
        draft_based_on_version: string;
      }>("/admin/quote-rules/draft", "PUT", token, { rules });
      setSavedQuoteRuleDraft(saved.draft_rules, saved.draft_based_on_version);
      setRuleNotice({ tone: "info", text: "草稿已保存，尚未发布。" });
    } catch (error) {
      setRuleNotice({
        tone: "error",
        text: error instanceof Error ? error.message : "报价规则草稿无效。",
      });
    } finally {
      setBusy(false);
    }
  }

  /** Saves the current draft and computes example quote diffs against the active rule version. */
  async function previewQuoteRuleDraft() {
    if (!token) return;
    setBusy(true);
    setRuleNotice(null);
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
      setRuleNotice({ tone: "info", text: "示例差异已计算，当前生效规则未改变。" });
    } catch (error) {
      setRuleNotice({
        tone: "error",
        text: error instanceof Error ? error.message : "无法预览报价规则。",
      });
    } finally {
      setBusy(false);
    }
  }

  /** Publishes the previewed draft as a new immutable quote rule version. */
  async function publishQuoteRuleDraft() {
    if (!token || !quoteRules || !rulePreview) return;
    if (rulePreview.current_version !== quoteRules.current_version) {
      setRuleNotice({ tone: "error", text: "当前规则版本已变化，请重新预览后再发布。" });
      setRulePreview(null);
      return;
    }
    setBusy(true);
    setRuleNotice(null);
    try {
      await send("/admin/quote-rules/publish", "POST", token, {});
      setRulePreview(null);
      setRuleNotice({ tone: "success", text: "已发布新的不可变规则版本。" });
      await refreshQuoteRules(token);
    } catch (error) {
      setRuleNotice({
        tone: "error",
        text: error instanceof Error ? error.message : "规则发布失败。",
      });
    } finally {
      setBusy(false);
    }
  }

  /** Republishes a historical rule version's content as a new immutable version. */
  async function rollBackQuoteRules(version: string) {
    if (!token) return;
    setBusy(true);
    setRuleNotice(null);
    try {
      await send(`/admin/quote-rules/versions/${version}/rollback`, "POST", token, {});
      setRulePreview(null);
      setRuleNotice({ tone: "success", text: `已将 ${version} 作为新版本发布。` });
      await refreshQuoteRules(token);
    } catch (error) {
      setRuleNotice({
        tone: "error",
        text: error instanceof Error ? error.message : "报价规则回退失败。",
      });
    } finally {
      setBusy(false);
    }
  }

  /** Copies the active one-time plaintext key to the clipboard and marks it copied. */
  async function copyOneTimeKey() {
    if (!oneTimeKey || !navigator.clipboard?.writeText) return;
    try {
      await navigator.clipboard.writeText(oneTimeKey);
      setKeyCopied(true);
    } catch {
      setKeyCopied(false);
    }
  }

  /** Closes the one-time key modal and wipes the plaintext key from component state. */
  function closeOneTimeKey() {
    setOneTimeKey(null);
    setKeyCopied(false);
  }

  /** Clears all in-memory session data and returns to the login view. */
  function logOut() {
    setToken(null);
    setView("login");
    setOneTimeKey(null);
    setKeyCopied(false);
    setSubjects([]);
    setProjects([]);
    setDiagnostics([]);
    setQuoteRules(null);
    setRulePreview(null);
    setRuleNotice(null);
    setNotice(null);
    setActiveSection("authorization");
  }

  if (view === "login") {
    return (
      <main className="auth-page">
        <section className="auth-card" aria-labelledby="login-title">
          <div className="brand-wordmark">
            <span className="brand-rule" aria-hidden="true" />
            <span>BGSA</span>
          </div>
          <h1 id="login-title">管理员登录</h1>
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
            {notice && <p className={`notice ${notice.tone}`} role="alert">{notice.text}</p>}
            <button className="primary-button" disabled={busy} type="submit">
              {busy ? "正在登录…" : "登录"}
            </button>
          </form>
        </section>
      </main>
    );
  }

  if (view === "change-password") {
    return (
      <main className="auth-page">
        <section className="auth-card" aria-labelledby="password-title">
          <div className="brand-wordmark">
            <span className="brand-rule" aria-hidden="true" />
            <span>BGSA</span>
          </div>
          <h1 id="password-title">首次登录需要修改密码</h1>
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
                placeholder="至少 12 位"
                minLength={12}
                value={newPassword}
                onChange={(event) => setNewPassword(event.target.value)}
                required
              />
            </label>
            {notice && <p className={`notice ${notice.tone}`} role="alert">{notice.text}</p>}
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
        <div className="sidebar-brand">
          <div className="brand-wordmark">
            <span className="brand-rule" aria-hidden="true" />
            <span>BGSA</span>
          </div>
        </div>
        <nav className="sidebar-nav" aria-label="控制台导航">
          {NAV_SECTIONS.map((section) => (
            <a
              key={section.id}
              className={`nav-item${activeSection === section.id ? " active" : ""}`}
              href={`#${section.id}`}
              aria-current={activeSection === section.id ? "location" : undefined}
              onClick={() => setActiveSection(section.id)}
            >
              {section.label}
            </a>
          ))}
        </nav>
        <div className="sidebar-footer">
          <span className="session-user">{username || "admin"}</span>
          <button className="text-button" onClick={logOut} type="button">退出登录</button>
        </div>
      </aside>

      <section className="main-content">
        <header className="topbar">
          <h1>访问授权</h1>
          <div className="topbar-actions">
            <button
              className="secondary-button"
              disabled={busy}
              onClick={() => void refreshDashboard()}
              type="button"
            >
              刷新
            </button>
          </div>
        </header>

        {notice && (
          <p
            className={`notice ${notice.tone}`}
            role={notice.tone === "error" ? "alert" : "status"}
          >
            {notice.text}
          </p>
        )}

        <section className="overview-strip" aria-label="概要">
          <article className="overview-cell">
            <span className="overview-label">访问主体</span>
            <strong className="overview-value">{subjects.length}</strong>
          </article>
          <article className="overview-cell">
            <span className="overview-label">配置项目</span>
            <strong className="overview-value">{projects.length}</strong>
          </article>
          <article className="overview-cell overview-policy">
            <span className="overview-policy-title">一次性试用模式</span>
            <label className="toggle-switch">
              <input
                className="toggle-input"
                aria-label="一次性试用模式"
                type="checkbox"
                checked={trialEnabled}
                disabled={busy}
                onChange={(event) => void updateTrialPolicy(event.target.checked)}
              />
              <span className="toggle-track" aria-hidden="true">
                <span className="toggle-thumb" />
              </span>
              <span className="toggle-state">{trialEnabled ? "已开启" : "已关闭"}</span>
            </label>
          </article>
        </section>

        <section className="panel" id="authorization">
          <div className="panel-heading">
            <div className="panel-title-group">
              <h2>访问主体</h2>
              <span className="subtle-count">{subjects.length} 条</span>
            </div>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>访问主体编号</th>
                  <th>项目额度</th>
                  <th>已创建项目</th>
                  <th>状态</th>
                  <th>客户访问密钥</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {subjects.map((subject) => (
                  <tr key={subject.subject_id}>
                    <td><span className="cell-id">{subject.subject_id}</span></td>
                    <td>
                      <div className="quota-control">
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
                        >
                          保存
                        </button>
                      </div>
                    </td>
                    <td className="cell-num">{subject.projects_created}</td>
                    <td>
                      <span className={`status-badge ${subject.status === "active" ? "success" : "danger"}`}>
                        {subject.status === "active" ? "正常" : "已封禁"}
                      </span>
                    </td>
                    <td>
                      {subject.access_key ? (
                        <span
                          className={`status-badge ${
                            subject.access_key.status === "active"
                              ? "success"
                              : subject.access_key.status === "paused"
                                ? "warning"
                                : "danger"
                          }`}
                        >
                          {subject.access_key.status === "active"
                            ? "有效"
                            : subject.access_key.status === "paused"
                              ? "已暂停"
                              : "已撤销"}
                        </span>
                      ) : (
                        <span className="muted">尚未发放</span>
                      )}
                    </td>
                    <td>
                      <div className="action-group">
                        {subject.access_key ? (
                          <>
                            <button
                              className="link-button"
                              disabled={busy}
                              onClick={() => void changeKey(subject.subject_id, "rotate")}
                              type="button"
                            >
                              重新发放
                            </button>
                            {subject.access_key.status === "active" && (
                              <button
                                className="link-button"
                                disabled={busy}
                                onClick={() => void updateKeyStatus(subject.subject_id, "paused")}
                                type="button"
                              >
                                暂停
                              </button>
                            )}
                            {subject.access_key.status === "paused" && (
                              <button
                                className="link-button"
                                disabled={busy}
                                onClick={() => void updateKeyStatus(subject.subject_id, "active")}
                                type="button"
                              >
                                恢复
                              </button>
                            )}
                            {subject.access_key.status !== "revoked" && (
                              <button
                                className="link-button danger-link"
                                disabled={busy}
                                onClick={() => void updateKeyStatus(subject.subject_id, "revoked")}
                                type="button"
                              >
                                撤销
                              </button>
                            )}
                          </>
                        ) : (
                          <button
                            className="link-button"
                            disabled={busy}
                            onClick={() => void changeKey(subject.subject_id, "issue")}
                            type="button"
                          >
                            发放密钥
                          </button>
                        )}
                        <button
                          className="link-button"
                          disabled={busy}
                          onClick={() => void updateSubject(subject.subject_id, {
                            status: subject.status === "active" ? "banned" : "active",
                          })}
                          type="button"
                        >
                          {subject.status === "active" ? "封禁" : "解除封禁"}
                        </button>
                        <button
                          className="link-button danger-link"
                          disabled={busy}
                          onClick={() => void deleteSubject(subject.subject_id)}
                          type="button"
                        >
                          删除主体
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
                {subjects.length === 0 && (
                  <tr><td className="empty-state" colSpan={6}>暂时没有访问主体。</td></tr>
                )}
              </tbody>
            </table>
          </div>
        </section>

        <section className="panel" id="projects">
          <div className="panel-heading">
            <div className="panel-title-group">
              <h2>配置项目</h2>
              <span className="subtle-count">{projects.length} 条</span>
            </div>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>项目编号</th>
                  <th>访问主体</th>
                  <th>报价状态</th>
                  <th>当前金额 / 规则</th>
                  <th>更新时间</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {projects.map((project) => (
                  <tr key={project.project_id}>
                    <td><span className="cell-id">{project.project_id}</span></td>
                    <td><span className="cell-id">{project.subject_id}</span></td>
                    <td>
                      <span
                        className={`status-badge ${
                          project.quote_status === "current"
                            ? "success"
                            : project.quote_status === "outdated"
                              ? "warning"
                              : ""
                        }`}
                      >
                        {project.quote_status === "current"
                          ? "当前报价"
                          : project.quote_status === "outdated"
                            ? "待重算报价"
                            : "尚无报价"}
                      </span>
                    </td>
                    <td className="cell-num">
                      {typeof project.quote_total_fen === "number"
                        ? `${formatCurrency(project.quote_total_fen)} · ${project.quote_rule_version ?? "—"}`
                        : "—"}
                    </td>
                    <td className="cell-num">{formatTimestamp(project.updated_at)}</td>
                    <td>
                      <button
                        className="link-button danger-link"
                        disabled={busy}
                        onClick={() => void deleteProject(project.project_id)}
                        type="button"
                      >
                        删除此项目
                      </button>
                    </td>
                  </tr>
                ))}
                {projects.length === 0 && (
                  <tr><td className="empty-state" colSpan={6}>还没有配置项目。</td></tr>
                )}
              </tbody>
            </table>
          </div>
        </section>

        <section className="panel" id="diagnostics">
          <div className="panel-heading">
            <div className="panel-title-group">
              <h2>AI 运行状态</h2>
              <span className="meta-tag">保留 7 天</span>
            </div>
            <span className="privacy-note">不显示对话、提示词、工具参数、模型响应或密钥</span>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>时间</th>
                  <th>访问主体 / 项目</th>
                  <th>操作 / 步骤</th>
                  <th>模型 / 工具</th>
                  <th>轮次</th>
                  <th>状态</th>
                  <th>项目版本</th>
                  <th>耗时</th>
                  <th>错误码</th>
                </tr>
              </thead>
              <tbody>
                {diagnostics.map((diagnostic) => {
                  const statusMeta = formatDiagnosticStatus(diagnostic.step_status);
                  return (
                    <tr key={diagnostic.diagnostic_id}>
                      <td className="cell-num">{formatTimestamp(diagnostic.created_at, true)}</td>
                      <td>
                        <span className="cell-id">{diagnostic.subject_id}</span>
                        <span className="cell-sub mono">{diagnostic.project_id}</span>
                      </td>
                      <td>
                        <span className="cell-id">{diagnostic.operation_id}</span>
                        <span className="cell-sub mono">{diagnostic.step_id}</span>
                      </td>
                      <td>
                        <span className="mono">{diagnostic.model_name}</span>
                        <span className="cell-sub mono">{diagnostic.tool_name ?? "对话"}</span>
                      </td>
                      <td className="cell-num">{diagnostic.round_number}</td>
                      <td>
                        <span className={`status-badge ${statusMeta.tone}`}>
                          {statusMeta.label}
                        </span>
                      </td>
                      <td className="cell-num">{diagnostic.project_version ?? "—"}</td>
                      <td className="cell-num">{diagnostic.elapsed_ms} ms</td>
                      <td className="cell-num">{diagnostic.error_code ?? "—"}</td>
                    </tr>
                  );
                })}
                {diagnostics.length === 0 && (
                  <tr><td className="empty-state" colSpan={9}>七天内没有诊断记录。</td></tr>
                )}
              </tbody>
            </table>
          </div>
        </section>

        <section className="panel" id="quote-rules">
          <div className="panel-heading">
            <div className="panel-title-group">
              <h2>报价规则版本</h2>
            </div>
            {quoteRules && (
              <span className="meta-tag">当前生效规则 {quoteRules.current_version}</span>
            )}
          </div>
          <div className="quote-rule-editor">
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
              <button
                className="secondary-button"
                disabled={busy}
                onClick={() => void saveQuoteRuleDraft()}
                type="button"
              >
                保存草稿
              </button>
              <button
                className="secondary-button"
                disabled={busy}
                onClick={() => void previewQuoteRuleDraft()}
                type="button"
              >
                预览示例差异
              </button>
              <button
                className="primary-button compact-button"
                disabled={busy || !rulePreview}
                onClick={() => void publishQuoteRuleDraft()}
                type="button"
              >
                发布新版本
              </button>
            </div>
            {ruleNotice && (
              <p
                className={`notice ${ruleNotice.tone}`}
                role={ruleNotice.tone === "error" ? "alert" : "status"}
              >
                {ruleNotice.text}
              </p>
            )}
            {rulePreview && (
              <div className="rule-preview" aria-label="报价规则预览结果">
                <div className="rule-preview-header">
                  基于 {rulePreview.current_version} 的示例差异
                </div>
                <div className="table-wrap">
                  <table className="preview-diff-table">
                    <thead>
                      <tr>
                        <th>示例</th>
                        <th className="num-col">当前报价</th>
                        <th className="num-col">草稿报价</th>
                        <th className="num-col">差额</th>
                      </tr>
                    </thead>
                    <tbody>
                      {rulePreview.previews.map((preview) => (
                        <tr key={preview.example_index}>
                          <td className="cell-num">示例 {preview.example_index + 1}</td>
                          <td className="cell-num num-col">
                            {formatCurrency(preview.current_quote.total_fen)}
                          </td>
                          <td className="cell-num num-col">
                            {formatCurrency(preview.draft_quote.total_fen)}
                          </td>
                          <td
                            className={`cell-num num-col ${
                              preview.difference_fen > 0
                                ? "delta-up"
                                : preview.difference_fen < 0
                                  ? "delta-down"
                                  : "delta-flat"
                            }`}
                          >
                            {formatCurrency(preview.difference_fen, true)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
            <div className="table-wrap">
              <table className="rule-version-table">
                <thead>
                  <tr>
                    <th>规则版本</th>
                    <th>发布时间</th>
                    <th>来源版本</th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {(quoteRules?.versions ?? []).map((version) => (
                    <tr key={version.version}>
                      <td>
                        <span className="version-cell">
                          <span className="cell-id">{version.version}</span>
                          {version.version === currentRuleVersion && (
                            <span className="status-badge accent">当前</span>
                          )}
                        </span>
                      </td>
                      <td className="cell-num">{formatTimestamp(version.published_at, true)}</td>
                      <td className="cell-id">{version.source_version ?? "初始规则"}</td>
                      <td>
                        {version.version !== currentRuleVersion && (
                          <button
                            className="link-button"
                            disabled={busy}
                            onClick={() => void rollBackQuoteRules(version.version)}
                            type="button"
                          >
                            发布此版本内容作为新版本
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </section>
      </section>

      {oneTimeKey && (
        <div className="modal-backdrop">
          <section className="key-modal" role="dialog" aria-modal="true" aria-labelledby="key-title">
            <h2 id="key-title">客户访问密钥</h2>
            <p className="key-warning">仅此一次显示，关闭后不可查看</p>
            <code className="key-value">{oneTimeKey}</code>
            <div className="modal-actions">
              <button className="secondary-button" onClick={() => void copyOneTimeKey()} type="button">
                {keyCopied ? "已复制" : "复制密钥"}
              </button>
              <button className="primary-button" onClick={closeOneTimeKey} type="button">
                关闭明文密钥
              </button>
            </div>
          </section>
        </div>
      )}
    </main>
  );
}

export default App;

/** Formats a cent-denominated integer amount into tabular Chinese Yuan currency text. */
function formatCurrency(amountFen: number, includeSign = false): string {
  const absAmount = (Math.abs(amountFen) / 100).toLocaleString("zh-CN", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  const sign = amountFen < 0 ? "-" : includeSign && amountFen > 0 ? "+" : "";
  return `${sign}¥${absAmount}`;
}

/** Converts an ISO timestamp string into compact tabular date-time format. */
function formatTimestamp(raw?: string | null, withSeconds = false): string {
  if (!raw) return "—";
  const match = raw.match(/^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})(?::(\d{2}))?/);
  if (!match) return raw;
  return withSeconds && match[3] ? `${match[1]} ${match[2]}:${match[3]}` : `${match[1]} ${match[2]}`;
}

/** Maps diagnostic step status codes to localized Chinese labels and semantic badge tones. */
function formatDiagnosticStatus(
  status: AdminDiagnostic["step_status"],
): { label: string; tone: "success" | "danger" | "" } {
  if (status === "committed") return { label: "已提交", tone: "success" };
  if (status === "failed") return { label: "失败", tone: "danger" };
  return { label: "已完成", tone: "" };
}
