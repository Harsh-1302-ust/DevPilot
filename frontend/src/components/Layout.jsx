import { NavLink, Outlet, useNavigate } from "react-router-dom";
import { useAuth } from "../auth/AuthContext";

const navItems = [
  { to: "/", label: "Dashboard", icon: "◎" },
  { to: "/repositories", label: "Repositories", icon: "▤" },
  { to: "/chat", label: "Chat", icon: "✦" },
  { to: "/agents", label: "Agents", icon: "⚙" },
  { to: "/approvals", label: "Approvals", icon: "✔" },
  { to: "/monitoring", label: "Monitoring", icon: "▥" },
];

export default function Layout() {
  const { user, logout } = useAuth();
  const navigate = useNavigate();

  return (
    <div className="flex min-h-screen bg-slate-950 text-slate-100">
      <aside className="sticky top-0 flex h-screen w-64 shrink-0 flex-col border-r border-slate-800/80 bg-slate-900/60 p-4 backdrop-blur">
        <div className="mb-8 flex items-center gap-2 px-2">
          <div className="grid h-9 w-9 place-items-center rounded-xl bg-gradient-to-br from-indigo-500 to-violet-600 font-bold">
            D
          </div>
          <div className="text-lg font-bold tracking-tight">
            Dev<span className="text-indigo-400">Pilot</span>
          </div>
        </div>
        <nav className="flex flex-col gap-1">
          {navItems.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.to === "/"}
              className={({ isActive }) =>
                `flex items-center gap-3 rounded-xl px-3 py-2.5 text-sm transition ${
                  isActive
                    ? "bg-indigo-600/90 text-white shadow-lg shadow-indigo-900/30"
                    : "text-slate-400 hover:bg-slate-800/80 hover:text-slate-100"
                }`
              }
            >
              <span className="w-4 text-center opacity-80">{item.icon}</span>
              {item.label}
            </NavLink>
          ))}
        </nav>
        <div className="mt-auto rounded-xl border border-slate-800 bg-slate-950/60 p-3 text-sm">
          <div className="truncate text-slate-300">{user?.name}</div>
          <div className="truncate text-xs text-slate-500">{user?.email}</div>
          <button
            onClick={() => {
              logout();
              navigate("/login");
            }}
            className="mt-3 w-full rounded-lg px-3 py-2 text-left text-slate-400 hover:bg-slate-800 hover:text-slate-100"
          >
            Log out
          </button>
        </div>
      </aside>
      <main className="min-w-0 flex-1 overflow-auto p-8">
        <Outlet />
      </main>
    </div>
  );
}
