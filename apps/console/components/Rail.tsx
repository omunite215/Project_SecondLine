import { logout } from "@/app/login/actions";
import { TourButton } from "@/components/tour/Tour";
import { Compass } from "lucide-react";
import { NavLinks } from "./NavLinks";

export function Rail({ who }: { who: { userId: string; role: string } | null }) {
  return (
    <aside className="rail" aria-label="Console">
      <div className="mark">Second-Line<small>Review console for an AI reconciliation agent. Synthetic data only.</small></div>
      {who && <NavLinks />}
      <div className="who" id="tour-who">
        {who ? (
          <>
            <div>Signed in as <span className="mono">{who.userId}</span></div>
            <div className="muted">role: {who.role}</div>
            <TourButton><Compass aria-hidden size={16} /> Take the tour</TourButton>
            <form action={logout}><button type="submit">Sign out</button></form>
          </>
        ) : (
          <span className="muted">Not signed in</span>
        )}
      </div>
    </aside>
  );
}
