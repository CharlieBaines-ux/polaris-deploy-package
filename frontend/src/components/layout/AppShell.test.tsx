import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { vi } from "vitest";
import type { Me } from "../../api/client";
import { AppShell } from "./AppShell";

const me: Me = {
  email: "lhr@x.com", role: "local_hr", role_label: "Local HR", permissions: [],
  pages: [{ path: "/employees", label: "Employee Register" }, { path: "/positions", label: "Positions & Headcount" }],
  scope_business_unit_ids: [], scope_division_ids: [],
};
vi.mock("../../features/auth/AuthContext", () => ({ useAuth: () => ({ me, loading: false, login: vi.fn(), logout: vi.fn(), refreshMe: vi.fn() }) }));

test("the navigation lists exactly the pages the server gave this login", () => {
  render(<MemoryRouter><AppShell /></MemoryRouter>);
  const nav = screen.getByRole("navigation", { name: "Primary" });
  expect(within(nav).getAllByRole("link").map((a) => a.textContent)).toEqual(["Employee Register", "Positions & Headcount"]);
  expect(screen.getByText(/Local HR/)).toBeInTheDocument();
});
