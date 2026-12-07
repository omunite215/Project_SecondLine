import { KeyTable } from "@/components/KeyTable";
import { Refusal } from "@/components/Refusal";
import { Provenance, Tag, When } from "@/components/bits";
import { api } from "@/lib/ledger";
import { requireSession } from "@/lib/session";
import type { BreakItem } from "@/lib/types";

const STATUS: BreakItem["status"][] = ["OPEN", "CLASSIFIED", "PENDING_APPROVAL", "RESOLVED", "ESCALATED"];
const SYMPTOM: BreakItem["symptom"][] = ["CASH_DIFFERENCE", "POSITION_DIFFERENCE", "UNMATCHED_TRADE", "SETTLEMENT_FAILURE", "REFERENCE_MISMATCH"];
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

type Q = { ns?: string; status?: string; symptom?: string; currency?: string; opened_from?: string };

export default async function Breaks({ searchParams }: { searchParams: Promise<Q> }) {
  const s = await requireSession();
  const q = await searchParams;
  const ns = q.ns && UUID.test(q.ns) ? q.ns : undefined;
  const r = await api.breaks(s.token, { ns });
  const items = r.ok ? r.value.items.filter((b) =>
    (!q.status || b.status === q.status) && (!q.symptom || b.symptom === q.symptom) &&
    (!q.currency || b.currency === q.currency.toUpperCase()) && (!q.opened_from || b.opened_at >= q.opened_from)) : [];
  return (
    <>
      <h1>Breaks <Provenance /></h1>
      <p className="lede">
        The operations queue: symptoms only (the ledger holds no root causes). Filters apply to this page of up to 100
        breaks. Severity and side-by-side internal / custodian evidence are <span className="label">PLANNED</span>: the review
        API does not serve them yet.
      </p>
      <form className="filters" method="get">
        <div><label htmlFor="ns">Namespace</label><input id="ns" name="ns" defaultValue={ns ?? ""} placeholder="all" pattern="[0-9a-f-]{36}" /></div>
        <div><label htmlFor="status">Status</label><select id="status" name="status" defaultValue={q.status ?? ""}><option value="">any</option>{STATUS.map((x) => <option key={x} value={x}>{x.toLowerCase().replaceAll("_", " ")}</option>)}</select></div>
        <div><label htmlFor="symptom">Symptom</label><select id="symptom" name="symptom" defaultValue={q.symptom ?? ""}><option value="">any</option>{SYMPTOM.map((x) => <option key={x} value={x}>{x.toLowerCase().replaceAll("_", " ")}</option>)}</select></div>
        <div><label htmlFor="currency">Currency</label><input id="currency" name="currency" defaultValue={q.currency ?? ""} maxLength={3} pattern="[A-Za-z]{3}" style={{ minWidth: "5rem" }} /></div>
        <div><label htmlFor="opened_from">Opened on or after</label><input id="opened_from" name="opened_from" type="date" defaultValue={q.opened_from ?? ""} /></div>
        <button type="submit">Filter</button>
      </form>
      {!r.ok ? <Refusal r={r.refusal} /> : items.length === 0 ? <p className="notice">No breaks match.</p> : (
        <KeyTable caption={`${items.length} of ${r.value.items.length} break(s) on this page`}>
          <thead><tr><th>Break</th><th>Status</th><th>Symptom</th><th className="num">Cash difference</th><th className="num">Quantity difference</th><th>Opened</th><th className="num">State version</th></tr></thead>
          <tbody>
            {items.map((b) => (
              <tr key={`${b.ns}:${b.break_id}`}>
                <td className="mono">{b.break_id}</td>
                <td><Tag v={b.status} /></td>
                <td>{b.symptom.toLowerCase().replaceAll("_", " ")}</td>
                <td className="num mono">{b.cash_difference ? `${b.cash_difference} ${b.currency ?? ""}` : "—"}</td>
                <td className="num mono">{b.quantity_difference ? `${b.quantity_difference} ${b.isin ?? ""}` : "—"}</td>
                <td><When at={b.opened_at} /></td>
                <td className="num">{b.state_version}</td>
              </tr>
            ))}
          </tbody>
        </KeyTable>
      )}
    </>
  );
}
