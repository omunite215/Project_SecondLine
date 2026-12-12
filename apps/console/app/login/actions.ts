"use server";
import { redirect } from "next/navigation";
import { api } from "@/lib/ledger";
import { clearSession, saveSession } from "@/lib/session";

export type LoginState = { error?: string } | undefined;

export async function login(_prev: LoginState, form: FormData): Promise<LoginState> {
  const userId = String(form.get("user_id") ?? "").trim();
  const secret = String(form.get("login_secret") ?? "");
  if (!userId || !secret) return { error: "Enter your reviewer id and the dev login secret." };
  const r = await api.login(userId, secret);
  if (!r.ok) {
    // One answer for unknown id and wrong secret (the ledger's own rule); the secret is never echoed.
    return { error: r.refusal.error_code === "RETRYABLE_UNAVAILABLE" ? "The review API is unavailable." : "Sign-in refused." };
  }
  await saveSession(r.value);
  redirect("/approvals");
}

export async function logout(): Promise<void> {
  await clearSession();
  redirect("/login");
}
