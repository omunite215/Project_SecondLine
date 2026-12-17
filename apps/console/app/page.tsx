// SH-16: the overview. The trust chain first (what the system is), then live counts from the review API (what is in
// it now), then where to go. Every count links to the screen that shows its rows.
import { LiveCounts } from "@/components/LiveCounts";
import { Pipeline } from "@/components/Pipeline";
import { TourButton } from "@/components/tour/Tour";
import { loadOverview } from "@/lib/breaks";
import { requireSession } from "@/lib/session";

export default async function Overview() {
  const s = await requireSession();
  const counts = await loadOverview(s.token);
  const at = Date.now();

  return (
    <>
      <div className="mb-5 flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1>Overview</h1>
          <p className="lede mb-0">
            An LLM agent investigates cash and position breaks for one fictional bank. This console is where people check
            what it did: approve what it may not do alone, read every decision, and compare control settings.
          </p>
        </div>
        <TourButton className="primary px-4 py-2">
          Take the guided tour
        </TourButton>
      </div>

      <Pipeline />

      <LiveCounts initial={counts} at={at} />
    </>
  );
}
