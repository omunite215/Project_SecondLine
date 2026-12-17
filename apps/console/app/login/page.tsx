import { ShieldCheck, Inbox, ScrollText } from "lucide-react";
import { LoginForm } from "./LoginForm";

const ROLES = [
  { Icon: Inbox, title: "Checkers decide holds", body: "Approve or reject what policy held, with a reason code. Never a hold you made." },
  { Icon: ScrollText, title: "Everyone reads the trace", body: "Every proposal, policy answer and receipt of a run, in order." },
  { Icon: ShieldCheck, title: "The ledger enforces it", body: "This console only asks. Each rule is checked again by the ledger's review API." },
];

export default function LoginPage() {
  return (
    <div className="grid max-w-5xl items-start gap-10 lg:grid-cols-[minmax(0,26rem)_minmax(0,1fr)]">
      <section className="rounded-2xl border border-rule bg-surface p-6">
        <h1>Sign in</h1>
        <p className="mb-2 text-[.92rem] text-ink-2">
          Synthetic reviewers only (<span className="mono">infra/review/users.json</span>). The token stays on the console
          server; your browser holds only an httpOnly cookie.
        </p>
        <LoginForm />
      </section>
      <ul className="m-0 grid list-none gap-5 p-0 lg:pt-4" aria-label="What this console is for">
        {ROLES.map(({ Icon, title, body }) => (
          <li key={title} className="flex gap-3">
            <Icon aria-hidden size={18} strokeWidth={1.75} className="mt-0.5 shrink-0 text-teal" />
            <div><p className="m-0 font-semibold">{title}</p><p className="m-0 text-[.92rem] text-ink-2">{body}</p></div>
          </li>
        ))}
      </ul>
    </div>
  );
}
