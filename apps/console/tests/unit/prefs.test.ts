// SH-16: UI preferences live in a TanStack Store persisted to localStorage. Only display choices are stored — never
// a token, an id or any API data — and anything unreadable falls back to the defaults.
import { describe, expect, it } from "vitest";
import { DEFAULT_PREFS, parsePrefs, prefsStore, serializePrefs, setSort, setDensity } from "../../lib/prefs";

describe("SH_16 prefs", () => {
  it("SH_16_prefs_unreadable_storage_falls_back_to_defaults", () => {
    for (const raw of [null, "", "not json", "[]", "42", '{"density":"huge"}', '{"sort":{"approvals":"x"}}']) {
      expect(parsePrefs(raw)).toEqual(DEFAULT_PREFS);
    }
  });
  it("SH_16_prefs_keeps_only_known_fields_and_tables", () => {
    const raw = JSON.stringify({
      density: "compact", motion: "paused", token: "secret-value",
      sort: { approvals: [{ id: "requested", desc: true }], unknown_table: [{ id: "x", desc: false }], runs: [{ id: 5 }] },
    });
    const p = parsePrefs(raw);
    expect(p).toEqual({ density: "compact", motion: "paused", sort: { approvals: [{ id: "requested", desc: true }] } });
    expect(serializePrefs(p)).not.toContain("secret-value");
  });
  it("SH_16_prefs_store_setters_update_state", () => {
    setDensity("compact");
    setSort("runs", [{ id: "created", desc: false }]);
    expect(prefsStore.state.density).toBe("compact");
    expect(prefsStore.state.sort.runs).toEqual([{ id: "created", desc: false }]);
    setDensity("comfortable");
    setSort("runs", []);
    expect(prefsStore.state.sort.runs).toBeUndefined();
  });
});
