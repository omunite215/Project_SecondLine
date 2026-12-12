import "server-only";
// OM-21: the reviewer token lives only in an httpOnly, SameSite=Strict cookie (Secure outside dev) that expires with
// the token. The browser never sees it; every ledger call is made by the console server (lib/ledger.ts).
import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import type { LoginResponse, Role } from "./types";

const TOKEN = "sl_review_token";
const WHO = "sl_review_who"; // user_id + role for the rail; not a credential, and the ledger re-derives both from the token

export type Session = { token: string; userId: string; role: Role };

export async function saveSession(l: LoginResponse): Promise<void> {
  const jar = await cookies();
  const expires = new Date(l.expires_at);
  const base = { httpOnly: true, sameSite: "strict" as const, secure: process.env.NODE_ENV === "production", path: "/", expires };
  jar.set(TOKEN, l.token, base);
  jar.set(WHO, JSON.stringify({ userId: l.user_id, role: l.role }), base);
}

export async function clearSession(): Promise<void> {
  const jar = await cookies();
  jar.delete(TOKEN);
  jar.delete(WHO);
}

export async function session(): Promise<Session | null> {
  const jar = await cookies();
  const token = jar.get(TOKEN)?.value;
  const who = jar.get(WHO)?.value;
  if (!token || !who) return null;
  try {
    const w = JSON.parse(who) as { userId: string; role: Role };
    return { token, userId: w.userId, role: w.role };
  } catch {
    return null;
  }
}

export async function requireSession(): Promise<Session> {
  const s = await session();
  if (!s) redirect("/login");
  return s;
}
