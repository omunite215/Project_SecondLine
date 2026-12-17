"use client";
// SH-16: TanStack Form for the fields (checked on blur and on submit), useActionState for the server action that signs
// in. The secret goes to the console server only; the server action re-checks both fields with the same rules.
import { useForm } from "@tanstack/react-form";
import { startTransition, useActionState } from "react";
import { FieldError } from "@/components/ui/FieldError";
import { reviewerIdError, secretError } from "@/lib/forms";
import { login } from "./actions";

export function LoginForm() {
  const [state, action, pending] = useActionState(login, undefined);
  const form = useForm({
    defaultValues: { user_id: "", login_secret: "" },
    onSubmit: ({ value }) => {
      const fd = new FormData();
      fd.set("user_id", value.user_id.trim());
      fd.set("login_secret", value.login_secret);
      startTransition(() => action(fd));
    },
  });
  return (
    <form noValidate aria-describedby={state?.error ? "login-error" : undefined}
      onSubmit={(e) => { e.preventDefault(); void form.handleSubmit(); }}>
      <form.Field name="user_id" validators={{ onBlur: ({ value }) => reviewerIdError(value), onSubmit: ({ value }) => reviewerIdError(value) }}>
        {(f) => (
          <div>
            <label htmlFor="user_id">Reviewer id</label>
            <input id="user_id" name="user_id" autoComplete="username" placeholder="usr_00001001" className="w-full"
              value={f.state.value} onChange={(e) => f.handleChange(e.target.value)} onBlur={f.handleBlur}
              aria-invalid={f.state.meta.errors.length > 0} aria-describedby="user_id-error" />
            <FieldError id="user_id-error" errors={f.state.meta.errors} />
          </div>
        )}
      </form.Field>
      <form.Field name="login_secret" validators={{ onSubmit: ({ value }) => secretError(value) }}>
        {(f) => (
          <div>
            <label htmlFor="login_secret">Dev login secret</label>
            <input id="login_secret" name="login_secret" type="password" autoComplete="current-password" className="w-full"
              value={f.state.value} onChange={(e) => f.handleChange(e.target.value)} onBlur={f.handleBlur}
              aria-invalid={f.state.meta.errors.length > 0} aria-describedby="login_secret-error" />
            <FieldError id="login_secret-error" errors={f.state.meta.errors} />
          </div>
        )}
      </form.Field>
      <div className="actions">
        <button type="submit" className="primary" disabled={pending}>{pending ? "Signing in…" : "Sign in"}</button>
      </div>
      {state?.error && <div id="login-error" className="refusal" role="alert">{state.error}</div>}
    </form>
  );
}
