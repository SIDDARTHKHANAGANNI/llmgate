import { NavLink, Outlet } from "react-router-dom";

const links = [
  { to: "/", label: "Dashboard", hint: "Traffic & cost" },
  { to: "/playground", label: "Playground", hint: "Streaming chat" },
  { to: "/keys", label: "API Keys", hint: "Auth & budgets" },
];

export default function Layout({ onLogout }: { onLogout: () => void }) {
  return (
    <div className="flex min-h-screen">
      <aside className="hidden w-64 shrink-0 border-r border-slate-800/80 bg-slate-950/60 px-5 py-6 backdrop-blur lg:block">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-gradient-to-br from-indigo-500 to-violet-600 text-lg font-bold text-white shadow-lg shadow-indigo-900/50">
            L
          </div>
          <div>
            <div className="text-sm font-semibold tracking-wide text-white">LLMGate</div>
            <div className="text-[11px] uppercase tracking-widest text-slate-500">
              self-hosted gateway
            </div>
          </div>
        </div>

        <nav className="mt-9 space-y-1">
          {links.map((link) => (
            <NavLink
              key={link.to}
              to={link.to}
              end={link.to === "/"}
              className={({ isActive }) =>
                `block rounded-lg px-3 py-2.5 transition ${
                  isActive
                    ? "bg-indigo-500/15 text-indigo-200 ring-1 ring-indigo-500/30"
                    : "text-slate-400 hover:bg-slate-900 hover:text-slate-200"
                }`
              }
            >
              <div className="text-sm font-medium">{link.label}</div>
              <div className="text-[11px] text-slate-500">{link.hint}</div>
            </NavLink>
          ))}
        </nav>

        <div className="mt-9 rounded-xl border border-slate-800 bg-slate-900/40 p-3">
          <div className="text-[11px] uppercase tracking-widest text-slate-500">
            Observability
          </div>
          <a
            href="http://localhost:9090"
            target="_blank"
            rel="noreferrer"
            className="mt-2 block text-sm text-slate-300 hover:text-indigo-300"
          >
            Prometheus →
          </a>
          <a
            href="http://localhost:3001"
            target="_blank"
            rel="noreferrer"
            className="mt-1 block text-sm text-slate-300 hover:text-indigo-300"
          >
            Grafana →
          </a>
          <a
            href="http://localhost:8000/docs"
            target="_blank"
            rel="noreferrer"
            className="mt-1 block text-sm text-slate-300 hover:text-indigo-300"
          >
            API docs →
          </a>
        </div>

        <button
          type="button"
          onClick={onLogout}
          className="mt-9 w-full rounded-lg border border-slate-800 px-3 py-2 text-sm text-slate-400 transition hover:border-rose-500/40 hover:text-rose-300"
        >
          Sign out
        </button>
      </aside>

      <main className="min-w-0 flex-1 px-4 py-5 sm:px-8 sm:py-8">
        <div className="mx-auto max-w-7xl">
          <div className="mb-6 flex items-center justify-between lg:hidden">
            <div className="text-lg font-semibold text-white">LLMGate</div>
            <button
              type="button"
              onClick={onLogout}
              className="text-sm text-slate-400 hover:text-rose-300"
            >
              Sign out
            </button>
          </div>
          <div className="mb-6 flex gap-2 overflow-x-auto lg:hidden">
            {links.map((link) => (
              <NavLink
                key={link.to}
                to={link.to}
                end={link.to === "/"}
                className={({ isActive }) =>
                  `whitespace-nowrap rounded-full px-3 py-1.5 text-xs ${
                    isActive
                      ? "bg-indigo-500/20 text-indigo-200"
                      : "bg-slate-900 text-slate-400"
                  }`
                }
              >
                {link.label}
              </NavLink>
            ))}
          </div>
          <Outlet />
        </div>
      </main>
    </div>
  );
}
