import { LoginForm } from "./LoginForm";

export default function LoginPage() {
  return (
    <>
      <h1>Sign in</h1>
      <p className="lede">
        Synthetic reviewers only (<span className="mono">infra/review/users.json</span>). The token stays on the console
        server; your browser holds only an httpOnly cookie. The ledger decides every permission.
      </p>
      <LoginForm />
    </>
  );
}
