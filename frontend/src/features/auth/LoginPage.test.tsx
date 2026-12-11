import { render, screen } from "@testing-library/react";
import { AuthProvider } from "./AuthContext";
import { LoginPage } from "./LoginPage";

test("login form renders accessible fields and brand button", () => {
  render(<AuthProvider><LoginPage /></AuthProvider>);
  expect(screen.getByLabelText("Email")).toBeInTheDocument();
  expect(screen.getByLabelText("Password")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Sign in" })).toHaveClass("bg-brand");
});
