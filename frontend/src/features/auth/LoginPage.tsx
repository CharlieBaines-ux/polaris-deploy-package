import { useState, type FormEvent } from "react";
import { useAuth } from "./AuthContext";

export function LoginPage() {
  const { login } = useAuth();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function onSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    setBusy(true); setError(null);
    try { await login(String(f.get("email")), String(f.get("password"))); }
    catch { setError("Incorrect email or password."); }
    finally { setBusy(false); }
  }

  const inp = "mt-1 w-full border border-white/30 bg-white rounded px-3 py-2 text-ink";
  return (
    <main className="min-h-screen bg-[#150a3a] bg-[length:100%_auto] bg-top bg-no-repeat [@media(min-aspect-ratio:16/9)]:bg-cover [@media(min-aspect-ratio:16/9)]:bg-center flex flex-col items-center px-4 pb-4 md:px-8 md:pb-8
                   justify-start pt-[calc(56.3vw+1rem)] [@media(min-aspect-ratio:16/9)]:justify-end [@media(min-aspect-ratio:16/9)]:pt-8"
      style={{ backgroundImage: "url(/brand/polaris-login.webp)" }}>
      <h1 className="sr-only">Polaris Workforce Intelligence: sign in</h1>
      <form onSubmit={onSubmit} aria-label="Sign in"
        className="w-full max-w-3xl rounded-lg bg-[#150a3a]/85 backdrop-blur-sm border border-white/20 p-4 md:p-5 text-white shadow-xl
                   grid gap-3 md:grid-cols-[1fr_1fr_auto] items-end">
        <label className="block text-sm">Email
          <input name="email" type="email" required autoComplete="username" className={inp} />
        </label>
        <label className="block text-sm">Password
          <input name="password" type="password" required autoComplete="current-password" className={inp} />
        </label>
        <button disabled={busy} className="bg-brand hover:bg-brand-hover text-white rounded px-6 py-2 font-medium disabled:opacity-60 md:h-10">
          {busy ? "Signing in…" : "Sign in"}
        </button>
        {error && <p role="alert" className="text-sm text-red-200 md:col-span-3">{error}</p>}
      </form>
    </main>
  );
}
