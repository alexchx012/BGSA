import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import App from "../src/App";

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("administrator access management", () => {
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("forces an initial password change before showing the dashboard", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ access_token: "admin-session", must_change_password: true }))
      .mockResolvedValueOnce(new Response(null, { status: 204 }))
      .mockResolvedValueOnce(jsonResponse({ enabled: true }))
      .mockResolvedValueOnce(jsonResponse([]))
      .mockResolvedValueOnce(jsonResponse([]))
      .mockResolvedValueOnce(jsonResponse({ current_version: "simulated-v1", draft_rules: {}, versions: [] }));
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
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ access_token: "admin-session", must_change_password: false }))
      .mockResolvedValueOnce(jsonResponse({ enabled: false }))
      .mockResolvedValueOnce(jsonResponse([
        {
          subject_id: "subject-1",
          project_limit: 2,
          projects_created: 1,
          status: "active",
          created_at: "2026-01-01T00:00:00+00:00",
          access_key: null,
        },
      ]))
      .mockResolvedValueOnce(jsonResponse([{ project_id: "project-1", subject_id: "subject-1" }]))
      .mockResolvedValueOnce(jsonResponse({ current_version: "simulated-v1", draft_rules: {}, versions: [] }))
      .mockResolvedValueOnce(jsonResponse({
        key_id: "key-1",
        access_key: "one-time-secret-value",
        status: "active",
      }, 201))
      .mockResolvedValueOnce(jsonResponse({ enabled: false }))
      .mockResolvedValueOnce(jsonResponse([]))
      .mockResolvedValueOnce(jsonResponse([{ project_id: "project-1", subject_id: "subject-1" }]))
      .mockResolvedValueOnce(jsonResponse({ current_version: "simulated-v1", draft_rules: {}, versions: [] }));
    vi.stubGlobal("fetch", fetchMock);

    render(<App />);
    fireEvent.change(screen.getByLabelText("管理员账号"), { target: { value: "admin" } });
    fireEvent.change(screen.getByLabelText("密码"), { target: { value: "secure-password" } });
    fireEvent.click(screen.getByRole("button", { name: "登录" }));

    fireEvent.click(await screen.findByRole("button", { name: "发放密钥" }));
    expect(await screen.findByText("one-time-secret-value")).toBeInTheDocument();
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
});
