import { StrictMode, Suspense, lazy } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import type { ReactElement } from "react";
import { firstPath, visiblePages } from "./app/pages";
import { AppShell } from "./components/layout/AppShell";
import { AuthProvider, useAuth } from "./features/auth/AuthContext";
import { LoginPage } from "./features/auth/LoginPage";
import { NotAvailable } from "./features/placeholder/NotAvailable";
import "./styles/index.css";

const EmployeeRegister = lazy(() => import("./features/employees/EmployeeRegister").then((m) => ({ default: m.EmployeeRegister })));
const AdminHubPage = lazy(() => import("./features/administration/AdminHubPage").then((m) => ({ default: m.AdminHubPage })));
const DashboardPage = lazy(() => import("./features/dashboard/DashboardPage").then((m) => ({ default: m.DashboardPage })));
const FinancePage = lazy(() => import("./features/finance/FinancePage").then((m) => ({ default: m.FinancePage })));
const OrgPlanningPage = lazy(() => import("./features/org-design/OrgPlanningPage").then((m) => ({ default: m.OrgPlanningPage })));
const HiringPage = lazy(() => import("./features/hiring/HiringPage").then((m) => ({ default: m.HiringPage })));
const AlertsPage = lazy(() => import("./features/alerts/AlertsPage").then((m) => ({ default: m.AlertsPage })));
const PositionsPage = lazy(() => import("./features/positions/PositionsPage").then((m) => ({ default: m.PositionsPage })));
const ExternalWorkforcePage = lazy(() => import("./features/external-workforce/ExternalWorkforcePage").then((m) => ({ default: m.ExternalWorkforcePage })));
const LoginsPage = lazy(() => import("./features/logins/LoginsPage").then((m) => ({ default: m.LoginsPage })));

// One element per page; a login only gets routes for the pages the server lists for it (see /auth/me `pages`).
const ELEMENTS: Record<string, ReactElement> = {
  "/dashboard": <DashboardPage />, "/alerts": <AlertsPage />, "/employees": <EmployeeRegister />,
  "/external-workforce": <ExternalWorkforcePage />, "/positions": <PositionsPage />, "/hiring": <HiringPage />,
  "/budgets": <FinancePage />, "/organisation-design": <OrgPlanningPage />,
  "/administration": <AdminHubPage />,
  "/logins": <LoginsPage />,
};

function Gate() {
  const { me, loading } = useAuth();
  if (loading) return <p className="p-6 text-ink-2">Loading…</p>;
  if (!me) return <LoginPage />;
  const home = firstPath(me);
  return (
    <Suspense fallback={<p className="p-6 text-ink-2">Loading…</p>}>
    <Routes>
      <Route element={<AppShell />}>
        <Route index element={home ? <Navigate to={home} replace /> : <NotAvailable />} />
        {visiblePages(me).map((p) => <Route key={p.path} path={p.path} element={ELEMENTS[p.path]} />)}
        <Route path="*" element={<NotAvailable />} />
      </Route>
    </Routes>
    </Suspense>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode><BrowserRouter><AuthProvider><Gate /></AuthProvider></BrowserRouter></StrictMode>,
);
