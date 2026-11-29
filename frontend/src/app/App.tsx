import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, NavLink, Navigate, Route, Routes } from "react-router-dom";
import { ModeBand } from "../components/ModeBand";
import { Backtesting } from "../pages/Backtesting";
import { Login } from "../pages/Login";
import { Market } from "../pages/Market";
import { Overview } from "../pages/Overview";
import { TradeLog } from "../pages/TradeLog";
import { Paper } from "../pages/Paper";
import { Patterns } from "../pages/Patterns";
import { Reports } from "../pages/Reports";
import { Signals } from "../pages/Signals";
import { Strategies } from "../pages/Strategies";
import { useSession } from "../store/session";

export const PAGES = [
  { path: "/", label: "Overview", element: <Overview /> },
  { path: "/market", label: "Market analysis", element: <Market /> },
  { path: "/strategies", label: "Strategies", element: <Strategies /> },
  { path: "/patterns", label: "Patterns", element: <Patterns /> },
  { path: "/signals", label: "Signals", element: <Signals /> },
  { path: "/paper", label: "Paper trading", element: <Paper /> },
  { path: "/trades", label: "Trade log", element: <TradeLog /> },
  { path: "/backtesting", label: "Backtesting", element: <Backtesting /> },
  { path: "/reports", label: "Reports", element: <Reports /> },
];

export function Shell() {
  const { role, signOut } = useSession();
  return (
    <div className="shell">
      <ModeBand />
      <aside className="rail">
        <div className="brand">Index Research Desk<small>NIFTY 50 and NIFTY Bank</small></div>
        <nav aria-label="Pages">
          {PAGES.map((p) => <NavLink key={p.path} to={p.path} end={p.path === "/"}>{p.label}</NavLink>)}
        </nav>
        <div className="who">Signed in as {role}<br /><button className="btn quiet" style={{ marginTop: 8 }} onClick={signOut}>Sign out</button></div>
      </aside>
      <main className="main">
        <Routes>
          {PAGES.map((p) => <Route key={p.path} path={p.path} element={p.element} />)}
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </main>
    </div>
  );
}

export function makeClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: 1, staleTime: 5_000, refetchOnWindowFocus: false } } });
}

export default function App({ client = makeClient() }: { client?: QueryClient }) {
  const token = useSession((s) => s.token);
  return (
    <QueryClientProvider client={client}>
      <BrowserRouter>{token ? <Shell /> : <Login />}</BrowserRouter>
    </QueryClientProvider>
  );
}
