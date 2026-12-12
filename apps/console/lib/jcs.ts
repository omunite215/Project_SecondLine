// RFC 8785 JSON Canonicalization Scheme for the console's digest recompute (ADR-011). Contract values here are strings,
// safe integers, booleans, null, arrays and objects; any non-integer number or unsafe integer is refused (money is a
// decimal string everywhere, golden rule 3). Keys sort by UTF-16 code units, which is JavaScript's default order.
export function canonicalize(value: unknown): string {
  if (value === null || typeof value === "boolean") return JSON.stringify(value);
  if (typeof value === "string") return JSON.stringify(value);
  if (typeof value === "number") {
    if (!Number.isSafeInteger(value)) throw new Error("JCS: only safe integers (money is a decimal string)");
    return JSON.stringify(value);
  }
  if (Array.isArray(value)) return "[" + value.map(canonicalize).join(",") + "]";
  if (typeof value === "object") {
    const o = value as Record<string, unknown>;
    return "{" + Object.keys(o).sort().map((k) => JSON.stringify(k) + ":" + canonicalize(o[k])).join(",") + "}";
  }
  throw new Error(`JCS: unsupported ${typeof value}`);
}

/** ADR-011: the digest fields only, evidence_refs sorted by (record_id, version). */
export const DIGEST_FIELDS = ["run_id", "break_id", "tool_schema_version", "type", "reason_code", "parameters",
  "evidence_refs", "expected_state_version"] as const;

export function digestInput(action: Record<string, unknown>): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const f of DIGEST_FIELDS) if (f in action) out[f] = action[f];
  const refs = out.evidence_refs;
  if (Array.isArray(refs)) {
    out.evidence_refs = [...refs].sort((a, b) => {
      const x = a as { record_id: string; version: number }, y = b as { record_id: string; version: number };
      return x.record_id < y.record_id ? -1 : x.record_id > y.record_id ? 1 : x.version - y.version;
    });
  }
  return out;
}

export async function actionDigest(action: Record<string, unknown>): Promise<string> {
  const bytes = new TextEncoder().encode(canonicalize(digestInput(action)));
  const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
  return "sha256:" + Array.from(hash, (b) => b.toString(16).padStart(2, "0")).join("");
}
