import Link from "next/link";
import { StatusTabs } from "@/components/StatusTabs";
import { ApprovalsTable } from "@/components/table/tables";
import { ChevronRight } from "lucide-react";
import { Refusal } from "@/components/Refusal";
import { Provenance } from "@/components/bits";
import { api } from "@/lib/ledger";
import { requireSession } from "@/lib/session";
import type { ApprovalStatus } from "@/lib/types";

const STATUSES: ApprovalStatus[] = ["PENDING", "APPROVED", "REJECTED", "EXPIRED"];

export default async function Approvals({ searchParams }: { searchParams: Promise<{ status?: string; cursor?: string }> }) {
  const s = await requireSession();
  const p = await searchParams;
  const status = STATUSES.includes(p.status as ApprovalStatus) ? p.status : p.status === "all" ? undefined : "PENDING";
  const r = await api.approvals(s.token, { status, cursor: p.cursor });
  return (
    <>
      <h1 id="tour-approvals">Approvals <Provenance /></h1>
      <p className="lede">
        Actions the agent proposed that policy held for a checker (maker-checker, ADR-021). A decision binds the action
        digest; a changed action needs a new hold. {s.role === "checker" ? "You can decide holds you did not make." : "Your role reads only; checkers decide."}
      </p>
      <StatusTabs label="Hold status" current={status ?? "all"}
        options={[...STATUSES, "all" as const].map((x) => ({ value: x, label: x === "all" ? "All" : x[0] + x.slice(1).toLowerCase(), href: `/approvals?status=${x}` }))} />
      <div id="tour-approvals-list">
      {!r.ok ? <Refusal r={r.refusal} /> : r.value.items.length === 0 ? (
        <p className="notice">No {status?.toLowerCase() ?? ""} holds.</p>
      ) : (
        <ApprovalsTable rows={r.value.items} />
      )}
      </div>
      {r.ok && r.value.next_cursor && (
        <p><Link href={`/approvals?status=${status ?? "all"}&cursor=${r.value.next_cursor}`} className="inline-flex items-center gap-1">Next page <ChevronRight aria-hidden size={16} strokeWidth={1.75} /></Link></p>
      )}
    </>
  );
}
