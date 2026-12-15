"use client";
// OM-21: live updates. The stream comes through the console's own proxy (/api/runs/<id>/events); each event re-reads the
// trace from the server. If the stream drops or is refused (503: too many streams), the page polls every 5 s instead.
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

export function LiveTrace({ runId }: { runId: string }) {
  const router = useRouter();
  const [mode, setMode] = useState<"connecting" | "live" | "polling">("connecting");
  useEffect(() => {
    let poll: ReturnType<typeof setInterval> | undefined;
    const es = new EventSource(`/api/runs/${runId}/events`);
    const refresh = () => router.refresh();
    es.onopen = () => setMode("live");
    es.addEventListener("receipt", refresh);
    es.addEventListener("decision", refresh);
    es.onerror = () => {
      es.close();
      setMode("polling");
      if (!poll) poll = setInterval(refresh, 5000);
    };
    return () => { es.close(); if (poll) clearInterval(poll); };
  }, [runId, router]);
  return (
    <p className="live muted" role="status" aria-live="polite">
      <span className={`dot${mode === "live" ? " on" : ""}`} aria-hidden />
      Updates: {mode === "live" ? "live stream" : mode === "polling" ? "polling every 5 s (stream unavailable)" : "connecting…"}
    </p>
  );
}
