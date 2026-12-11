import { Fragment, useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { ApiError, fetchRef, type RefItem } from "../../api/client";
import { useAuth } from "../auth/AuthContext";
import {
  createUser, fetchRoles, fetchUsers, resetPassword, updateUser, type LoginUser, type RoleInfo, type ScopeKind,
} from "./api";
import {
  codesFor, isLastActiveAdmin, MAX_PASSWORD, MIN_PASSWORD, needsNewScope, roleLabel, SCOPE_NOUN, SCOPE_SLUG, scopeBody,
  scopeSummary, toggleCode, validateNewLogin,
} from "./model";

const field = "mt-1 block w-full border border-line rounded px-3 py-2 bg-white text-sm";
const button = "bg-brand hover:bg-brand-hover text-white rounded px-4 py-2 text-sm disabled:opacity-60";
const message = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback);

/** Checkboxes for the business units, divisions or legal entities a login manages. Loads its own choices. */
function ScopePicker({ kind, value, onChange, required }: {
  kind: Exclude<ScopeKind, null>; value: string[]; onChange: (v: string[]) => void; required: boolean;
}) {
  const [options, setOptions] = useState<RefItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let live = true;
    setOptions(null); setError(null);
    fetchRef(SCOPE_SLUG[kind]).then((o) => { if (live) setOptions(o); })
      .catch((e: unknown) => { if (live) setError(message(e, `Could not load the ${SCOPE_NOUN[kind]}.`)); });
    return () => { live = false; };
  }, [kind, attempt]);
  // A code already held but since deactivated stays listed (and can be unticked), so a save never resends a hidden scope.
  const shown = (options ?? []).filter((o) => o.is_active || value.includes(o.code));
  return (
    <fieldset className="sm:col-span-2 lg:col-span-3">
      <legend className="text-sm">{SCOPE_NOUN[kind][0].toUpperCase() + SCOPE_NOUN[kind].slice(1)} they manage{required ? "" : " (leave empty for company-wide)"}</legend>
      {error ? <p role="alert" className="text-sm text-danger">{error} <button type="button" className="underline" onClick={() => setAttempt((n) => n + 1)}>Retry</button></p>
        : !options ? <p className="text-sm text-ink-2" role="status">Loading…</p> : (
        <div className="mt-1 flex flex-wrap gap-x-4 gap-y-1 max-h-40 overflow-y-auto border border-line rounded p-2 bg-white">
          {shown.map((o) => (
            <label key={o.code} className="text-sm flex items-center gap-1">
              <input type="checkbox" checked={value.includes(o.code)} onChange={() => onChange(toggleCode(value, o.code))} />{o.code} · {o.name}{o.is_active ? "" : " (inactive)"}
            </label>
          ))}
        </div>
      )}
    </fieldset>
  );
}

function NewLogin({ roles, onDone }: { roles: RoleInfo[]; onDone: () => void }) {
  const [form, setForm] = useState({ email: "", password: "", role: "" });
  const [codes, setCodes] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const role = roles.find((r) => r.role === form.role);
  async function submit(e: FormEvent) {
    e.preventDefault();
    const invalid = validateNewLogin({ ...form, role, codes });
    if (invalid) { setError(invalid); return; }
    setBusy(true); setError(null);
    try {
      await createUser({ email: form.email.trim(), password: form.password, role: form.role, ...scopeBody(role!.scope_kind, codes) });
      setForm({ email: "", password: "", role: "" }); setCodes([]); onDone();
    } catch (err) { setError(message(err, "Could not create the login.")); } finally { setBusy(false); }
  }
  return (
    <form onSubmit={submit} className="mt-3 bg-white border border-line rounded-lg p-4" aria-label="New login">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <label className="text-sm">Email<input type="email" required className={field} value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} /></label>
        <label className="text-sm">Initial password (at least {MIN_PASSWORD} characters)
          <input type="password" required minLength={MIN_PASSWORD} maxLength={MAX_PASSWORD} autoComplete="new-password" className={field} value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} /></label>
        <label className="text-sm">Role
          <select required className={field} value={form.role} onChange={(e) => { setForm({ ...form, role: e.target.value }); setCodes([]); }}>
            <option value="" disabled>Choose…</option>
            {roles.map((r) => <option key={r.role} value={r.role}>{r.label}</option>)}
          </select></label>
        {role?.scope_kind && <ScopePicker kind={role.scope_kind} value={codes} onChange={setCodes} required={role.scope_required} />}
      </div>
      {error && <p role="alert" className="mt-2 text-danger text-sm">{error}</p>}
      <button disabled={busy} className={`mt-3 ${button}`}>Create login</button>
    </form>
  );
}

function EditLogin({ user, users, roles, onDone, onCancel }: {
  user: LoginUser; users: LoginUser[]; roles: RoleInfo[]; onDone: () => void; onCancel: () => void;
}) {
  const current = roles.find((r) => r.role === user.role);
  const [roleKey, setRoleKey] = useState(user.role);
  const role = roles.find((r) => r.role === roleKey);
  const [codes, setCodes] = useState<string[]>(codesFor(current?.scope_kind ?? null, user.scope));
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const lastAdmin = isLastActiveAdmin(users, user);

  async function run(fn: () => Promise<unknown>, ok?: string) {
    setBusy(true); setError(null); setInfo(null);
    try { await fn(); if (ok) setInfo(ok); return true; } catch (e) { setError(message(e, "That did not work.")); return false; } finally { setBusy(false); }
  }
  async function save(e: FormEvent) {
    e.preventDefault();
    if (role?.scope_required && role.scope_kind && codes.length === 0) { setError(`Choose at least one of the ${SCOPE_NOUN[role.scope_kind]}`); return; }
    if (await run(() => updateUser(user.id, { role: roleKey, ...scopeBody(role?.scope_kind ?? null, codes) }))) onDone();
  }
  return (
    <div className="bg-surface-muted border-t border-line px-4 py-3">
      <form onSubmit={save} aria-label={`Edit ${user.email}`}>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          <label className="text-sm">Role
            <select className={field} value={roleKey} disabled={lastAdmin} onChange={(e) => {
              const next = roles.find((r) => r.role === e.target.value);
              setRoleKey(e.target.value);
              setCodes(needsNewScope(current, next) ? [] : codesFor(next?.scope_kind ?? null, user.scope));
            }}>{roles.map((r) => <option key={r.role} value={r.role}>{r.label}</option>)}</select></label>
          {role?.scope_kind && <ScopePicker kind={role.scope_kind} value={codes} onChange={setCodes} required={role.scope_required} />}
        </div>
        {lastAdmin && <p className="mt-2 text-sm text-ink-2">This is the only active administrator: its role cannot change and it cannot be deactivated.</p>}
        <div className="mt-3 flex flex-wrap gap-2">
          <button disabled={busy} className={button}>Save role and scope</button>
          <button type="button" className="text-sm underline" onClick={onCancel}>Close</button>
        </div>
      </form>
      <form className="mt-4 flex flex-wrap items-end gap-3" aria-label={`Reset password for ${user.email}`}
        onSubmit={async (e) => { e.preventDefault(); if (await run(() => resetPassword(user.id, password), "Password changed.")) setPassword(""); }}>
        <label className="text-sm">New password
          <input type="password" minLength={MIN_PASSWORD} required autoComplete="new-password" className={field} value={password} onChange={(e) => setPassword(e.target.value)} /></label>
        <button disabled={busy || password.length < MIN_PASSWORD} className={button}>Reset password</button>
      </form>
      {error && <p role="alert" className="mt-2 text-danger text-sm">{error}</p>}
      {info && <p role="status" className="mt-2 text-success text-sm">{info}</p>}
    </div>
  );
}

function RoleCatalogue({ roles }: { roles: RoleInfo[] }) {
  return (
    <div className="mt-3 space-y-2">
      {roles.map((r) => (
        <details key={r.role} className="bg-white border border-line rounded-lg px-4 py-2">
          <summary className="cursor-pointer text-sm font-medium">{r.label}
            <span className="ml-2 font-normal text-ink-2">{r.scope_kind ? `scoped to ${SCOPE_NOUN[r.scope_kind]}${r.scope_required ? " (required)" : ""}` : "company-wide"}</span></summary>
          <p className="mt-2 text-sm text-ink-2">{r.permissions.length ? r.permissions.join(", ") : "No permissions."}</p>
        </details>
      ))}
    </div>
  );
}

export function LoginsPage() {
  const { me, refreshMe } = useAuth();
  const [roles, setRoles] = useState<RoleInfo[] | null>(null);
  const [users, setUsers] = useState<LoginUser[] | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const latest = useRef(0);
  const reload = useCallback(async () => {
    const mine = ++latest.current;  // only the newest request may update the list
    try { const list = await fetchUsers(); if (mine === latest.current) setUsers(list); }
    catch (e) { if (mine === latest.current) setError(message(e, "Could not load logins.")); }
  }, []);
  useEffect(() => {
    fetchRoles().then(setRoles).catch((e: unknown) => setError(message(e, "Could not load roles.")));
    void reload();
  }, [reload]);

  async function setActive(u: LoginUser, active: boolean) {
    setBusy(true); setError(null);
    try { await updateUser(u.id, { is_active: active }); await reload(); } catch (e) { setError(message(e, "That did not work.")); } finally { setBusy(false); }
  }
  return (
    <section>
      <h1 className="text-2xl font-semibold">Logins &amp; Permissions</h1>
      <p className="mt-1 text-sm text-ink-2">Create logins, give each a role and the part of the organisation it manages, deactivate them or reset a password. What a role may do comes from the role; this page never gives a login extra permissions.</p>
      {error && <p role="alert" className="mt-3 text-danger">{error}</p>}
      {roles && <>
        <h2 className="mt-5 text-lg font-semibold">New login</h2>
        <NewLogin roles={roles} onDone={() => void reload()} />
      </>}
      <h2 className="mt-6 text-lg font-semibold">Logins</h2>
      {!users ? <p role="status" className="mt-2 text-ink-2">Loading…</p> : (
        <div className="mt-2 bg-white border border-line rounded-lg overflow-x-auto">
          <table className="min-w-full text-sm">
            <caption className="sr-only">Logins</caption>
            <thead className="bg-surface-muted text-left">
              <tr><th scope="col" className="px-3 py-2">Email</th><th scope="col" className="px-3 py-2">Role</th>
                <th scope="col" className="px-3 py-2">Scope</th><th scope="col" className="px-3 py-2">Status</th><th scope="col" className="px-3 py-2"><span className="sr-only">Actions</span></th></tr>
            </thead>
            <tbody>
              {users.map((u) => {
                const self = u.email === me?.email;
                const open = editing === u.id;
                return (
                  <Fragment key={u.id}>
                  <tr className="border-t border-line align-top">
                    <td className="px-3 py-1.5">{u.email}{self && <span className="ml-1 text-xs text-ink-2">(you)</span>}</td>
                    <td className="px-3 py-1.5 whitespace-nowrap">{roleLabel(roles ?? [], u.role)}</td>
                    <td className="px-3 py-1.5">{scopeSummary(u.scope)}</td>
                    <td className="px-3 py-1.5">{u.is_active ? "Active" : <span className="text-danger">Deactivated</span>}</td>
                    <td className="px-3 py-1.5 whitespace-nowrap">
                      {roles && <button type="button" className="underline mr-3" aria-expanded={open} aria-controls={`edit-${u.id}`} aria-label={`${open ? "Close editor for" : "Edit"} ${u.email}`} onClick={() => setEditing(open ? null : u.id)}>{open ? "Close" : "Edit"}</button>}
                      {!self && !isLastActiveAdmin(users, u) && (
                        <button type="button" disabled={busy} className={u.is_active ? "underline text-danger" : "underline"}
                          aria-label={`${u.is_active ? "Deactivate" : "Activate"} ${u.email}`}
                          onClick={() => { if (!u.is_active || window.confirm(`Deactivate ${u.email}? They are signed out at once.`)) void setActive(u, !u.is_active); }}>{u.is_active ? "Deactivate" : "Activate"}</button>)}
                    </td>
                  </tr>
                  {open && roles && (
                    <tr id={`edit-${u.id}`}><td colSpan={5} className="p-0">
                      <EditLogin key={JSON.stringify([u.role, u.scope])} user={u} users={users} roles={roles} onDone={() => { setEditing(null); void reload(); if (u.email === me?.email) void refreshMe(); }} onCancel={() => setEditing(null)} />
                    </td></tr>
                  )}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      <h2 className="mt-6 text-lg font-semibold">Roles and what they can do</h2>
      {roles ? <RoleCatalogue roles={roles} /> : <p role="status" className="mt-2 text-ink-2">Loading…</p>}
    </section>
  );
}
