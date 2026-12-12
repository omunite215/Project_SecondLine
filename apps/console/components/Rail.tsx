import { logout } from "@/app/login/actions";
import { NavLinks } from "./NavLinks";

export function Rail({ who }: { who: { userId: string; role: string } | null }) {
  return (
    <aside className="rail" aria-label="Console">
      <div className="mark">Second-Line<small>review console · synthetic data</small></div>
      {who && <NavLinks />}
      <div className="who">
        {who ? (
          <>
            <div>Signed in as <span className="mono">{who.userId}</span></div>
            <div className="muted">role: {who.role}</div>
            <form action={logout}><button type="submit">Sign out</button></form>
          </>
        ) : (
          <span className="muted">Not signed in</span>
        )}
      </div>
    </aside>
  );
}
