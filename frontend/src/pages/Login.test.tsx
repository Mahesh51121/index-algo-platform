import { beforeEach, describe, expect, it } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Login } from "./Login";
import { useSession } from "../store/session";
import { mockFetch } from "../test/fetchMock";

describe("Login", () => {
  beforeEach(() => { useSession.getState().signOut(); localStorage.clear(); sessionStorage.clear(); });

  it("signs in with the role the server reports and keeps the token out of browser storage", async () => {
    const calls = mockFetch({ "/system/whoami": { role: "operator" } });
    render(<Login />);
    await userEvent.type(screen.getByLabelText("Dashboard token"), "op-xyz");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(useSession.getState().role).toBe("operator"));
    expect(calls[0].auth).toBe("Bearer op-xyz");
    expect(localStorage.length + sessionStorage.length).toBe(0);
    expect(document.cookie).not.toContain("op-xyz");
  });

  it("explains a rejected token", async () => {
    mockFetch({ "/system/whoami": () => ({ status: 401, body: { detail: "Invalid token" } }) });
    render(<Login />);
    await userEvent.type(screen.getByLabelText("Dashboard token"), "nope");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("not accepted");
    expect(useSession.getState().token).toBeNull();
  });
});
