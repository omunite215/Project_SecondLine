"use client";
import { useActionState } from "react";
import { login } from "./actions";

export function LoginForm() {
  const [state, action, pending] = useActionState(login, undefined);
  return (
    <form action={action} aria-describedby={state?.error ? "login-error" : undefined}>
      <label htmlFor="user_id">Reviewer id</label>
      <input id="user_id" name="user_id" autoComplete="username" required pattern="^[a-z]{2,6}_[0-9A-Za-z]{8,32}$" placeholder="usr_00001001" />
      <label htmlFor="login_secret">Dev login secret</label>
      <input id="login_secret" name="login_secret" type="password" autoComplete="current-password" required />
      <div className="actions"><button type="submit" disabled={pending}>{pending ? "Signing in…" : "Sign in"}</button></div>
      {state?.error && <div id="login-error" className="refusal" role="alert">{state.error}</div>}
    </form>
  );
}
