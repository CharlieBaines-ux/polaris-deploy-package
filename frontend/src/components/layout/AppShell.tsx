import { NavLink, Outlet } from "react-router-dom";
import { visiblePages } from "../../app/pages";
import { useAuth } from "../../features/auth/AuthContext";

export function AppShell() {
  const { me, logout } = useAuth();
  return (
    <div className="min-h-screen">
      <div className="relative bg-[#761281] flex flex-col items-center">
        <img src="/brand/polaris-banner.webp" alt="Polaris Workforce Intelligence" className="block w-full max-w-3xl h-auto max-h-48 object-contain" />
        <div className="text-sm text-white pb-2 md:pb-0 md:absolute md:right-6 md:top-3 md:text-right">
          <span className="block">{me?.email} · {me?.role_label ?? me?.role}</span>
          <button onClick={logout} className="underline hover:text-brand-subtle">Sign out</button>
        </div>
      </div>
      <header className="md:sticky md:top-0 z-10 bg-white border-b border-line">
        <nav aria-label="Primary" className="px-4 md:px-6">
          <ul className="flex flex-wrap gap-x-1 py-2">
            {(me ? visiblePages(me) : []).map((n) => (
              <li key={n.path}>
                <NavLink to={n.path}
                  className={({ isActive }) =>
                    `block rounded px-3 py-2 text-sm whitespace-nowrap ${isActive ? "bg-brand-subtle text-brand font-medium" : "text-ink-2 hover:bg-surface-muted"}`}>
                  {n.label}
                </NavLink>
              </li>
            ))}
          </ul>
        </nav>
      </header>
      <main className="p-4 md:p-6 mx-auto w-full max-w-[110rem]"><Outlet /></main>
    </div>
  );
}
