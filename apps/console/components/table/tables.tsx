"use client";
// SH-16: the console's list tables. Specs live in a client module because their cell renderers are functions; the
// pages pass only the API rows they already fetched on the server.
import Link from "next/link";
import { Mono, Provenance, Tag, When } from "@/components/bits";
import { DataTable, type Spec } from "./DataTable";
import type { ApprovalDetail, BreakItem, Campaign, RunSummary } from "@/lib/types";

const words = (s: string) => s.toLowerCase().replaceAll("_", " ");

const APPROVALS: Spec<ApprovalDetail>[] = [
  { id: "status", header: "Status", value: (a) => a.status, cell: (a) => <Tag v={a.status} /> },
  { id: "approval", header: "Approval", value: (a) => a.request.approval_id,
    cell: (a) => <Link href={`/approvals/${a.request.approval_id}`}><Mono v={a.request.approval_id} /></Link> },
  { id: "action", header: "Action",
    value: (a) => (a.held_action ? `${words(a.held_action.type)} · ${words(a.held_action.reason_code)}` : "not shown (held before 2.13.0)"),
    cell: (a) => (a.held_action ? `${words(a.held_action.type)} · ${words(a.held_action.reason_code)}` : <span className="muted">not shown (held before 2.13.0)</span>) },
  { id: "break", header: "Break", value: (a) => a.held_action?.break_id ?? "—", className: "mono" },
  { id: "maker", header: "Maker", value: (a) => a.request.maker_id, className: "mono" },
  { id: "requested", header: "Requested", value: (a) => a.request.requested_at, cell: (a) => <When at={a.request.requested_at} /> },
  { id: "expires", header: "Expires", value: (a) => a.request.expires_at, cell: (a) => <When at={a.request.expires_at} /> },
  { id: "digest", header: "Digest", value: (a) => a.request.action_digest, cell: (a) => <Mono v={a.request.action_digest} />, sortable: false },
];

export function ApprovalsTable({ rows }: { rows: ApprovalDetail[] }) {
  return <DataTable id="approvals" caption={`${rows.length} hold(s)`} data={rows} specs={APPROVALS} rowKey={(a) => a.request.approval_id} />;
}

const RUNS: Spec<RunSummary>[] = [
  { id: "run", header: "Run", value: (x) => x.run_id, cell: (x) => <Link href={`/runs/${x.run_id}`}><Mono v={x.run_id} /></Link> },
  { id: "controls", header: "Controls", value: (x) => x.controls },
  { id: "status", header: "Status", value: (x) => `${x.status} ${x.halt_reason ?? ""}`.trim(),
    cell: (x) => <><Tag v={x.status} />{x.halt_reason && <span className="muted"> {words(x.halt_reason)}</span>}</> },
  { id: "agent", header: "Agent", value: (x) => x.agent_id, className: "mono" },
  { id: "created", header: "Created", value: (x) => x.created_at, cell: (x) => <When at={x.created_at} /> },
  { id: "provenance", header: "Provenance", value: () => "VERIFY", cell: () => <Provenance />, sortable: false },
];

export function RunsTable({ rows }: { rows: RunSummary[] }) {
  return <DataTable id="runs" caption={`${rows.length} run(s)`} data={rows} specs={RUNS} rowKey={(x) => x.run_id} />;
}

// Money and quantities stay decimal strings (golden rule 3): shown as served, sorted as text within the column.
const BREAKS: Spec<BreakItem>[] = [
  { id: "break", header: "Break", value: (b) => b.break_id, className: "mono" },
  { id: "status", header: "Status", value: (b) => b.status, cell: (b) => <Tag v={b.status} /> },
  { id: "symptom", header: "Symptom", value: (b) => words(b.symptom) },
  { id: "cash", header: "Cash difference", num: true, sortable: false, className: "mono",
    value: (b) => (b.cash_difference ? `${b.cash_difference} ${b.currency ?? ""}`.trim() : "—") },
  { id: "qty", header: "Quantity difference", num: true, sortable: false, className: "mono",
    value: (b) => (b.quantity_difference ? `${b.quantity_difference} ${b.isin ?? ""}`.trim() : "—") },
  { id: "opened", header: "Opened", value: (b) => b.opened_at, cell: (b) => <When at={b.opened_at} /> },
  { id: "version", header: "State version", value: (b) => b.state_version, num: true },
];

export function BreaksTable({ rows, caption }: { rows: BreakItem[]; caption: string }) {
  return <DataTable id="breaks" caption={caption} data={rows} specs={BREAKS} rowKey={(b) => `${b.ns}:${b.break_id}`} />;
}

const CAMPAIGNS: Spec<Campaign>[] = [
  { id: "campaign", header: "Campaign", value: (c) => c.campaign_id,
    cell: (c) => <Link href={`/validation/${c.campaign_id}`}><Mono v={c.campaign_id} /></Link> },
  { id: "title", header: "Title", value: (c) => c.title,
    cell: (c) => <>{c.title}{c.exploratory ? <> <span className="label">EXPLORATORY</span></> : null}</> },
  { id: "split", header: "Split", value: (c) => c.split },
  { id: "provenance", header: "Provenance", value: (c) => c.provenance, cell: (c) => <Provenance v={c.provenance} /> },
  { id: "status", header: "Status", value: (c) => c.status, cell: (c) => <Tag v={c.status} /> },
  { id: "arms", header: "Arms", value: (c) => c.arms.map((a) => a.arm_id).join(", "), className: "mono", sortable: false },
  { id: "graded", header: "Graded / planned", num: true, value: (c) => c.runs_graded, cell: (c) => `${c.runs_graded} / ${c.runs_planned}` },
  { id: "created", header: "Created", value: (c) => c.created_at, cell: (c) => <When at={c.created_at} /> },
];

export function CampaignsTable({ rows }: { rows: Campaign[] }) {
  return <DataTable id="campaigns" caption={`${rows.length} campaign(s)`} data={rows} specs={CAMPAIGNS} rowKey={(c) => c.campaign_id} />;
}
