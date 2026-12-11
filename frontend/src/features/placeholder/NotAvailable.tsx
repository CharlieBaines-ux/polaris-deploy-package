import { Link } from "react-router-dom";
import { firstPath } from "../../app/pages";
import { useAuth } from "../auth/AuthContext";

/** Shown for a page that does not exist or is not part of this login's tabs. */
export function NotAvailable() {
  const { me } = useAuth();
  const home = me ? firstPath(me) : null;
  return (
    <section>
      <h1 className="text-2xl font-semibold">Not available</h1>
      <p className="mt-2 text-ink-2">
        {home ? "That page is not part of your access, or does not exist." : "No pages are assigned to your login. Ask an administrator."}
      </p>
      {home && <p className="mt-3"><Link to={home} className="text-brand underline">Go to your first page</Link></p>}
    </section>
  );
}
