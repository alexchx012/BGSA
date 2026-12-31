import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import App from "../src/App";

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("administrator access management", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("forces an initial password change before showing the dashboard", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ access_token: "admin-session", must_change_password: true }))
      .mockResolvedValueOnce(new Response(null, { status: 204 }))
      .mockResolvedValueOnce(jsonResponse({ enabled: true }))
      .mockResolvedValueOnce(jsonResponse([]))
      .mockResolvedValueOnce(jsonResponse([]));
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
      .mockResolvedValueOnce(jsonResponse({
        key_id: "key-1",
        access_key: "one-time-secret-value",
        status: "active",
      }, 201));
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
});
