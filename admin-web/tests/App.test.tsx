import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import App from "../src/App";

/** Extracts the declaration block body for an exact CSS selector. */
function cssBlock(css: string, selector: string): string {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const match = css.match(new RegExp(`${escaped}\\s*\\{([^}]*)\\}`));
  if (!match) throw new Error(`Missing CSS selector: ${selector}`);
  return match[1];
}

/** Resolves a CSS color value or custom property reference to a hex color string. */
function resolveColor(css: string, value: string): string {
  const varMatch = value.trim().match(/^var\((--[a-z0-9-]+)\)$/i);
  if (!varMatch) return value.trim();
  const root = cssBlock(css, ":root");
  const tokenMatch = root.match(new RegExp(`${varMatch[1]}\\s*:\s*([^;]+);`));
  if (!tokenMatch) throw new Error(`Missing CSS token: ${varMatch[1]}`);
  return tokenMatch[1].trim();
}

/** Computes WCAG 2.1 relative luminance for a 6-digit hex color. */
function relativeLuminance(hex: string): number {
  const normalized = hex.replace("#", "");
  const channels = [0, 2, 4].map((offset) => {
    const srgb = Number.parseInt(normalized.slice(offset, offset + 2), 16) / 255;
    return srgb <= 0.04045 ? srgb / 12.92 : ((srgb + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2];
}

/** Computes WCAG 2.1 contrast ratio between two 6-digit hex colors. */
function contrastRatio(foregroundHex: string, backgroundHex: string): number {
  const l1 = relativeLuminance(foregroundHex);
  const l2 = relativeLuminance(backgroundHex);
  const lighter = Math.max(l1, l2);
  const darker = Math.min(l1, l2);
  return (lighter + 0.05) / (darker + 0.05);
}

/** Reads a single property value from a CSS declaration block. */
function cssProperty(block: string, property: string): string {
  const match = block.match(new RegExp(`${property}\\s*:\s*([^;]+);`));
  if (!match) throw new Error(`Missing CSS property: ${property}`);
  return match[1].trim();
}

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function fetchByRoute(routes: Record<string, () => Response>) {
  return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    const handler = routes[`${method} ${String(input)}`];
    return handler
      ? handler()
      : jsonResponse({ detail: { code: "unexpected_test_request" } }, 404);
  });
}

describe("administrator access management", () => {
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("forces an initial password change before showing the dashboard", async () => {
    const fetchMock = fetchByRoute({
      "POST /admin/auth/session": () =>
        jsonResponse({ access_token: "admin-session", must_change_password: true }),
      "POST /admin/auth/password": () => new Response(null, { status: 204 }),
      "GET /admin/settings/trial": () => jsonResponse({ enabled: true }),
      "GET /admin/subjects": () => jsonResponse([]),
      "GET /admin/projects": () => jsonResponse([]),
      "GET /admin/diagnostics?limit=100": () => jsonResponse([]),
      "GET /admin/quote-rules": () =>
        jsonResponse({ current_version: "simulated-v1", draft_rules: {}, versions: [] }),
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<App />);
    fireEvent.change(screen.getByLabelText("管理员账号"), { target: { value: "admin" } });
    fireEvent.change(screen.getByLabelText("密码"), { target: { value: "initial-password" } });
    fireEvent.click(screen.getByRole("button", { name: "登录" }));

    expect(await screen.findByRole("heading", { name: "首次登录需要修改密码" })).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("当前密码"), { target: { value: "initial-password" } });
    fireEvent.change(screen.getByLabelText("新密码"), { target: { value: "long-secure-password" } });
    fireEvent.click(screen.getByRole("button", { name: "保存新密码" }));

    expect(await screen.findByRole("heading", { name: "访问授权" })).toBeInTheDocument();
    expect(fetchMock.mock.calls[1][0]).toBe("/admin/auth/password");
  });

  it("shows a new access key once and keeps it out of browser storage", async () => {
    const subject = {
      subject_id: "subject-1",
      project_limit: 2,
      projects_created: 1,
      status: "active",
      created_at: "2026-01-01T00:00:00+00:00",
      access_key: null,
    };
    const fetchMock = fetchByRoute({
      "POST /admin/auth/session": () =>
        jsonResponse({ access_token: "admin-session", must_change_password: false }),
      "GET /admin/settings/trial": () => jsonResponse({ enabled: false }),
      "GET /admin/subjects": () => jsonResponse([subject]),
      "GET /admin/projects": () =>
        jsonResponse([{ project_id: "project-1", subject_id: "subject-1" }]),
      "GET /admin/diagnostics?limit=100": () => jsonResponse([]),
      "GET /admin/quote-rules": () =>
        jsonResponse({ current_version: "simulated-v1", draft_rules: {}, versions: [] }),
      "POST /admin/subjects/subject-1/access-key": () => jsonResponse({
        key_id: "key-1",
        access_key: "one-time-secret-value",
        status: "active",
      }, 201),
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<App />);
    fireEvent.change(screen.getByLabelText("管理员账号"), { target: { value: "admin" } });
    fireEvent.change(screen.getByLabelText("密码"), { target: { value: "secure-password" } });
    fireEvent.click(screen.getByRole("button", { name: "登录" }));

    const ruleDraft = JSON.stringify({ base_unit_price_fen: { card: 36 } });
    fireEvent.change(await screen.findByLabelText("报价规则草稿 JSON"), {
      target: { value: ruleDraft },
    });
    fireEvent.change(await screen.findByLabelText("subject-1 项目额度"), {
      target: { value: "9" },
    });
    fireEvent.click(await screen.findByRole("button", { name: "发放密钥" }));
    expect(await screen.findByText("one-time-secret-value")).toBeInTheDocument();
    expect(screen.getByLabelText("报价规则草稿 JSON")).toHaveValue(ruleDraft);
    expect(screen.getByLabelText("subject-1 项目额度")).toHaveValue("9");
    fireEvent.click(screen.getByRole("button", { name: "关闭明文密钥" }));

    await waitFor(() => expect(screen.queryByText("one-time-secret-value")).not.toBeInTheDocument());
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);
  });

  it("previews a rule draft before publishing an immutable rule version", async () => {
    const rules = { base_unit_price_fen: { card: 18 } };
    const draftRules = { base_unit_price_fen: { card: 36 } };
    const state = {
      current_version: "simulated-v1",
      current_rules: rules,
      draft_rules: rules,
      draft_based_on_version: "simulated-v1",
      versions: [{
        version: "simulated-v1",
        rules,
        published_by: null,
        published_at: "2026-01-01T00:00:00+00:00",
        source_version: null,
      }],
    };
    let publishedVersion = "simulated-v1";
    let savedRules = rules;
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      const method = init?.method ?? "GET";
      if (path === "/admin/auth/session") {
        return jsonResponse({ access_token: "admin-session", must_change_password: false });
      }
      if (path === "/admin/settings/trial") return jsonResponse({ enabled: true });
      if (path === "/admin/subjects" || path === "/admin/projects") return jsonResponse([]);
      if (path === "/admin/diagnostics?limit=100") return jsonResponse([]);
      if (path === "/admin/quote-rules") {
        return jsonResponse({
          ...state,
          current_version: publishedVersion,
          current_rules: publishedVersion === "simulated-v1" ? rules : draftRules,
          draft_rules: savedRules,
          versions: publishedVersion === "simulated-v1"
            ? state.versions
            : [{
              version: "simulated-v2",
              rules: draftRules,
              published_by: "admin-1",
              published_at: "2026-01-02T00:00:00+00:00",
              source_version: null,
            }, ...state.versions],
        });
      }
      if (path === "/admin/quote-rules/draft" && method === "PUT") {
        savedRules = JSON.parse(String(init?.body)).rules as typeof rules;
        return jsonResponse({ draft_rules: savedRules, draft_based_on_version: publishedVersion });
      }
      if (path === "/admin/quote-rules/preview") {
        return jsonResponse({
          current_version: publishedVersion,
          example_count: 1,
          previews: [{
            example_index: 0,
            current_quote: { total_fen: 1800000 },
            draft_quote: { total_fen: 3600000 },
            difference_fen: 1800000,
          }],
        });
      }
      if (path === "/admin/quote-rules/publish") {
        publishedVersion = "simulated-v2";
        return jsonResponse({ version: publishedVersion }, 201);
      }
      return jsonResponse({ detail: { code: "unexpected_test_request" } }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<App />);
    fireEvent.change(screen.getByLabelText("管理员账号"), { target: { value: "admin" } });
    fireEvent.change(screen.getByLabelText("密码"), { target: { value: "secure-password" } });
    fireEvent.click(screen.getByRole("button", { name: "登录" }));

    expect(await screen.findAllByText("当前生效规则 simulated-v1")).not.toHaveLength(0);
    expect(screen.getByRole("button", { name: "发布新版本" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("报价规则草稿 JSON"), {
      target: { value: JSON.stringify(draftRules) },
    });
    fireEvent.click(screen.getByRole("button", { name: "保存草稿" }));
    expect(await screen.findByText("草稿已保存，尚未发布。")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "预览示例差异" }));
    expect(await screen.findByLabelText("报价规则预览结果")).toHaveTextContent("+¥18,000.00");
    expect(screen.getByRole("button", { name: "发布新版本" })).toBeEnabled();
    fireEvent.change(screen.getByLabelText("报价规则草稿 JSON"), {
      target: { value: JSON.stringify({ ...draftRules, changed: true }) },
    });
    expect(screen.getByRole("button", { name: "发布新版本" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("报价规则草稿 JSON"), {
      target: { value: JSON.stringify(draftRules) },
    });
    fireEvent.click(screen.getByRole("button", { name: "预览示例差异" }));
    expect(await screen.findByLabelText("报价规则预览结果")).toHaveTextContent("+¥18,000.00");
    fireEvent.click(screen.getByRole("button", { name: "发布新版本" }));

    await waitFor(() => {
      const currentVersionRow = document.querySelector(".rule-version-table tbody tr");
      expect(currentVersionRow).toHaveTextContent("simulated-v2");
      expect(currentVersionRow).toHaveTextContent("当前");
    });
    expect(fetchMock.mock.calls.some(([path]) => path === "/admin/quote-rules/publish")).toBe(true);
  });

  it("shows only diagnostic allowlist fields and confirms scoped project deletion", async () => {
    let projectIsDeleted = false;
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      const method = init?.method ?? "GET";
      if (path === "/admin/auth/session") {
        return jsonResponse({ access_token: "admin-session", must_change_password: false });
      }
      if (path === "/admin/settings/trial") return jsonResponse({ enabled: true });
      if (path === "/admin/subjects") {
        return jsonResponse([{
          subject_id: "subject-1",
          project_limit: 1,
          projects_created: 1,
          status: "active",
          created_at: "2026-12-31T00:00:00+00:00",
          access_key: null,
        }]);
      }
      if (path === "/admin/projects" && method === "GET") {
        return jsonResponse(projectIsDeleted ? [] : [{
          project_id: "project-1",
          subject_id: "subject-1",
          created_at: "2026-12-31T00:00:00+00:00",
          updated_at: "2026-12-31T00:00:00+00:00",
          quote_status: "current",
          quote_rule_version: "simulated-v1",
          quote_total_fen: 12000,
        }]);
      }
      if (path === "/admin/diagnostics?limit=100") {
        return jsonResponse(projectIsDeleted ? [] : [{
          diagnostic_id: "diagnostic-1",
          subject_id: "subject-1",
          project_id: "project-1",
          operation_id: "operation-1",
          step_id: "step-1",
          model_name: "deepseek-flash",
          tool_name: "add_component",
          step_status: "committed",
          project_version: 2,
          round_number: 1,
          elapsed_ms: 42,
          error_code: null,
          created_at: "2026-12-31T00:00:00+00:00",
          conversation: "PRIVATE_CONVERSATION_BODY",
          prompt: "PRIVATE_MODEL_PROMPT",
          tool_arguments: "PRIVATE_TOOL_ARGUMENTS",
          model_response: "PRIVATE_MODEL_RESPONSE",
          api_key: "PRIVATE_API_KEY",
        }]);
      }
      if (path === "/admin/quote-rules") {
        return jsonResponse({
          current_version: "simulated-v1",
          current_rules: {},
          draft_rules: {},
          draft_based_on_version: "simulated-v1",
          versions: [],
        });
      }
      if (path === "/admin/projects/project-1" && method === "DELETE") {
        projectIsDeleted = true;
        return new Response(null, { status: 204 });
      }
      return jsonResponse({ detail: { code: "unexpected_test_request" } }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);
    const confirmation = vi.spyOn(window, "confirm").mockReturnValue(true);

    render(<App />);
    fireEvent.change(screen.getByLabelText("管理员账号"), { target: { value: "admin" } });
    fireEvent.change(screen.getByLabelText("密码"), { target: { value: "secure-password" } });
    fireEvent.click(screen.getByRole("button", { name: "登录" }));

    expect(await screen.findByRole("heading", { name: "AI 运行状态" })).toBeInTheDocument();
    expect(await screen.findByText(/deepseek-flash/)).toBeInTheDocument();
    expect(screen.getByText(/add_component/)).toBeInTheDocument();
    expect(
      screen.queryByText(/PRIVATE_(CONVERSATION_BODY|MODEL_PROMPT|TOOL_ARGUMENTS|MODEL_RESPONSE|API_KEY)/),
    ).not.toBeInTheDocument();
    expect(screen.getByText("不显示对话、提示词、工具参数、模型响应或密钥")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "删除此项目" }));
    expect(confirmation).toHaveBeenCalledWith(expect.stringContaining("对话、报价、变更、操作回执和诊断记录"));
    await waitFor(() => expect(screen.queryByText("project-1")).not.toBeInTheDocument());
    expect(fetchMock.mock.calls.some(([path, init]) => (
      path === "/admin/projects/project-1" && init?.method === "DELETE"
    ))).toBe(true);
  });

  it("omits decorative filler copy across login, password change, and dashboard", async () => {
    const fetchMock = fetchByRoute({
      "POST /admin/auth/session": () =>
        jsonResponse({ access_token: "admin-session", must_change_password: true }),
      "POST /admin/auth/password": () => new Response(null, { status: 204 }),
      "GET /admin/settings/trial": () => jsonResponse({ enabled: false }),
      "GET /admin/subjects": () => jsonResponse([]),
      "GET /admin/projects": () => jsonResponse([]),
      "GET /admin/diagnostics?limit=100": () => jsonResponse([]),
      "GET /admin/quote-rules": () =>
        jsonResponse({ current_version: "simulated-v1", draft_rules: {}, versions: [] }),
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<App />);
    expect(screen.getByRole("heading", { name: "管理员登录" })).toBeInTheDocument();
    expect(screen.queryByText("欢迎回来")).not.toBeInTheDocument();
    expect(screen.queryByText("使用管理员账号继续")).not.toBeInTheDocument();
    expect(screen.queryByText("管理员密码仅以安全哈希保存在服务端。")).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("管理员账号"), { target: { value: "ops-admin" } });
    fireEvent.change(screen.getByLabelText("密码"), { target: { value: "initial-password" } });
    fireEvent.click(screen.getByRole("button", { name: "登录" }));

    expect(await screen.findByRole("heading", { name: "首次登录需要修改密码" })).toBeInTheDocument();
    expect(screen.queryByText("账号安全")).not.toBeInTheDocument();
    expect(screen.getByLabelText("新密码")).toHaveAttribute("placeholder", "至少 12 位");

    fireEvent.change(screen.getByLabelText("当前密码"), { target: { value: "initial-password" } });
    fireEvent.change(screen.getByLabelText("新密码"), { target: { value: "long-secure-password" } });
    fireEvent.click(screen.getByRole("button", { name: "保存新密码" }));

    expect(await screen.findByRole("heading", { name: "访问授权" })).toBeInTheDocument();
    expect(screen.getByText("ops-admin")).toBeInTheDocument();
    for (const banned of [
      "管理空间",
      "安全会话已连接",
      "AD",
      "已登记主体",
      "服务端项目概要",
      "注册政策",
      "客户访问管理",
      "只读概要",
      "模拟计价",
      "BGSA 管理控制台 · 客户内容仅按授权边界处理",
      "修改草稿不会改变客户报价",
      "客户项目名称与配置内容不会显示在此列表中",
    ]) {
      expect(screen.queryByText(new RegExp(banned))).not.toBeInTheDocument();
    }
  });

  it("enforces no-wrap action buttons, WCAG AA secondary text contrast, and key modal width", () => {
    const css = readFileSync(resolve(import.meta.dirname, "../src/styles.css"), "utf8");

    for (const selector of [".primary-button", ".secondary-button", ".small-button"]) {
      const block = cssBlock(css, selector);
      expect(cssProperty(block, "white-space")).toBe("nowrap");
      expect(cssProperty(block, "flex-shrink")).toBe("0");
    }
    expect(cssProperty(cssBlock(css, ".quota-control input"), "flex-shrink")).toBe("0");

    const panelBg = resolveColor(css, cssProperty(cssBlock(css, ".panel-heading"), "background"));
    const surfaceBg = resolveColor(css, "var(--surface)");
    const hoverBg = resolveColor(css, "var(--surface-hover)");
    const privacyColor = resolveColor(css, cssProperty(cssBlock(css, ".privacy-note"), "color"));
    const subtleCountColor = resolveColor(css, cssProperty(cssBlock(css, ".subtle-count"), "color"));
    const cellSubColor = resolveColor(css, cssProperty(cssBlock(css, ".cell-sub"), "color"));

    expect(contrastRatio(privacyColor, panelBg)).toBeGreaterThanOrEqual(4.5);
    expect(contrastRatio(subtleCountColor, panelBg)).toBeGreaterThanOrEqual(4.5);
    expect(contrastRatio(cellSubColor, surfaceBg)).toBeGreaterThanOrEqual(4.5);
    expect(contrastRatio(cellSubColor, hoverBg)).toBeGreaterThanOrEqual(4.5);

    const keyModalWidth = cssProperty(cssBlock(css, ".key-modal"), "width");
    const widthMatch = keyModalWidth.match(/min\(100%,\s*(\d+)px\)/);
    expect(widthMatch).not.toBeNull();
    expect(Number(widthMatch?.[1])).toBeGreaterThanOrEqual(520);

    const keyValueBlock = cssBlock(css, ".key-value");
    expect(cssProperty(keyValueBlock, "overflow-wrap")).toBe("anywhere");
    expect(Number.parseFloat(cssProperty(keyValueBlock, "font-size"))).toBeLessThanOrEqual(12.5);
    expect(css).not.toContain(".tabular");
  });

  it("syncs topbar heading with active section, uses glossary error header, and throttles scroll spy", async () => {
    const rafCallbacks: FrameRequestCallback[] = [];
    let nextFrameId = 1;
    const rafSpy = vi.spyOn(window, "requestAnimationFrame").mockImplementation((cb) => {
      rafCallbacks.push(cb);
      return nextFrameId++;
    });
    const cancelSpy = vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => {});
    const confirmation = vi.spyOn(window, "confirm").mockReturnValue(true);

    const fetchMock = fetchByRoute({
      "POST /admin/auth/session": () =>
        jsonResponse({ access_token: "admin-session", must_change_password: false }),
      "GET /admin/settings/trial": () => jsonResponse({ enabled: false }),
      "GET /admin/subjects": () =>
        jsonResponse([{
          subject_id: "subject-1",
          project_limit: 3,
          projects_created: 1,
          status: "active",
          created_at: "2026-12-31T00:00:00+00:00",
          access_key: { key_id: "key-1", status: "paused" },
        }]),
      "GET /admin/projects": () =>
        jsonResponse([{
          project_id: "project-1",
          subject_id: "subject-1",
          created_at: "2026-12-31T00:00:00+00:00",
          updated_at: "2026-12-31T00:00:00+00:00",
          quote_status: "outdated",
          quote_rule_version: "simulated-v1",
          quote_total_fen: 12000,
        }]),
      "GET /admin/diagnostics?limit=100": () => jsonResponse([]),
      "GET /admin/quote-rules": () =>
        jsonResponse({ current_version: "simulated-v1", draft_rules: {}, versions: [] }),
      "DELETE /admin/subjects/subject-1": () => new Response(null, { status: 204 }),
    });
    vi.stubGlobal("fetch", fetchMock);

    const { unmount } = render(<App />);
    fireEvent.change(screen.getByLabelText("管理员账号"), { target: { value: "admin" } });
    fireEvent.change(screen.getByLabelText("密码"), { target: { value: "secure-password" } });
    fireEvent.click(screen.getByRole("button", { name: "登录" }));

    expect(await screen.findByRole("heading", { level: 1, name: "访问授权" })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "标准错误码" })).toBeInTheDocument();
    expect(screen.getByText("已暂停")).toBeInTheDocument();
    expect(screen.getByText("待重算报价")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("link", { name: "配置项目" }));
    expect(screen.getByRole("heading", { level: 1, name: "配置项目" })).toBeInTheDocument();

    const sectionTops: Record<string, number> = {
      authorization: -600,
      projects: -200,
      diagnostics: 80,
      "quote-rules": 500,
    };
    for (const [id, top] of Object.entries(sectionTops)) {
      const el = document.getElementById(id);
      expect(el).not.toBeNull();
      vi.spyOn(el as HTMLElement, "getBoundingClientRect").mockReturnValue({
        top,
        bottom: top + 320,
        left: 0,
        right: 800,
        width: 800,
        height: 320,
        x: 0,
        y: top,
        toJSON: () => ({}),
      });
    }

    fireEvent.scroll(window);
    fireEvent.scroll(window);
    expect(rafSpy).toHaveBeenCalledTimes(1);
    rafCallbacks.shift()?.(16);
    await waitFor(() => {
      expect(screen.getByRole("heading", { level: 1, name: "AI 诊断" })).toBeInTheDocument();
    });

    fireEvent.change(screen.getByLabelText("subject-1 项目额度"), { target: { value: "8" } });
    fireEvent.click(screen.getByRole("button", { name: "删除主体" }));
    expect(confirmation).toHaveBeenCalled();
    expect(await screen.findByText("已删除主体 subject-1")).toBeInTheDocument();

    fireEvent.scroll(window);
    expect(rafSpy).toHaveBeenCalledTimes(2);
    unmount();
    expect(cancelSpy).toHaveBeenCalledWith(2);
  });
});
