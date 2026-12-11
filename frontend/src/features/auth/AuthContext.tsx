import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { fetchMe, getToken, login as apiLogin, SESSION_ENDED_EVENT, setToken, type Me } from "../../api/client";

interface AuthState {
  me: Me | null; loading: boolean;
  login: (email: string, password: string) => Promise<void>;
  logout: () => void;
  /** Re-read the signed-in login (role, scope, tabs), e.g. after an administrator edits their own account. */
  refreshMe: () => Promise<void>;
}
const Ctx = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [loading, setLoading] = useState(Boolean(getToken()));

  useEffect(() => {
    if (!getToken()) return;
    fetchMe().then(setMe).catch(() => setToken(null)).finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    const onEnded = () => setMe(null);
    window.addEventListener(SESSION_ENDED_EVENT, onEnded);
    return () => window.removeEventListener(SESSION_ENDED_EVENT, onEnded);
  }, []);

  const login = useCallback(async (email: string, password: string) => {
    await apiLogin(email, password);
    setMe(await fetchMe());
  }, []);
  const logout = useCallback(() => { setToken(null); setMe(null); }, []);
  const refreshMe = useCallback(async () => { setMe(await fetchMe()); }, []);
  const value = useMemo(() => ({ me, loading, login, logout, refreshMe }), [me, loading, login, logout, refreshMe]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useAuth(): AuthState {
  const v = useContext(Ctx);
  if (!v) throw new Error("useAuth must be used inside AuthProvider");
  return v;
}
