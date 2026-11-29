import { useState } from "react";
import { api, ApiError } from "../services/api";
import { useSession } from "../store/session";

export function Login() {
  const signIn = useSession((s) => s.signIn);
  const [token, setToken] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const r = await api<{ role: "viewer" | "operator" }>("/system/whoami", { token });
      signIn(token, r.role);
    } catch (err) {
      setError(err instanceof ApiError && err.status === 401 ? "That token was not accepted. Use the viewer or operator token from the server's .env file." : "The backend could not be reached.");
    } finally {
      setBusy(false);
    }
  };
  return (
    <main className="login">
      <form className="panel" onSubmit={submit}>
        <header><h1>Index Research Desk</h1></header>
        <div className="body grid" style={{ gap: 12 }}>
          <p className="muted">Research and paper trading for NIFTY 50 and NIFTY Bank. Simulated trades only; no real orders are ever placed.</p>
          <label className="field">Dashboard token
            <input type="password" autoComplete="current-password" value={token} onChange={(e) => setToken(e.target.value)} />
          </label>
          <p className="muted" style={{ fontSize: 12 }}>The token is kept in memory for this tab only. Kite credentials never reach the browser.</p>
          {error && <p className="neg" role="alert">{error}</p>}
          <button className="btn" type="submit" disabled={!token || busy}>{busy ? "Checking…" : "Sign in"}</button>
        </div>
      </form>
    </main>
  );
}
