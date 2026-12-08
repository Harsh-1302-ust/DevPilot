// Small, reusable building blocks so every page looks like one product.

const TONES = {
  slate: "bg-slate-800 text-slate-300 ring-slate-700",
  indigo: "bg-indigo-500/15 text-indigo-300 ring-indigo-500/30",
  green: "bg-emerald-500/15 text-emerald-300 ring-emerald-500/30",
  amber: "bg-amber-500/15 text-amber-300 ring-amber-500/30",
  red: "bg-red-500/15 text-red-300 ring-red-500/30",
};

// Map a backend status word to a colour.
export function toneFor(status) {
  const s = String(status || "");
  if (["completed", "applied", "ready", "indexed", "passed", "approved", "ok"].includes(s)) return "green";
  if (["error", "failed", "rejected", "blocked", "timeout", "rolled_back"].includes(s)) return "red";
  if (["running", "queued", "indexing", "working", "pending", "retrying", "revision_requested"].includes(s)) return "amber";
  return "slate";
}

export function Badge({ tone = "slate", children }) {
  return (
    <span className={`inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${TONES[tone]}`}>
      {children}
    </span>
  );
}

export function Card({ title, action, children, className = "" }) {
  return (
    <section className={`rounded-2xl border border-slate-800 bg-slate-900/70 p-5 shadow-lg shadow-black/20 backdrop-blur ${className}`}>
      {(title || action) && (
        <header className="mb-4 flex items-center justify-between gap-3">
          {title && <h2 className="font-semibold tracking-tight text-slate-100">{title}</h2>}
          {action}
        </header>
      )}
      {children}
    </section>
  );
}

export function Stat({ label, value, hint, tone = "slate" }) {
  const accent = { slate: "text-slate-100", green: "text-emerald-300", amber: "text-amber-300", red: "text-red-300", indigo: "text-indigo-300" };
  return (
    <div className="rounded-2xl border border-slate-800 bg-gradient-to-br from-slate-900 to-slate-900/40 p-5">
      <div className={`text-3xl font-bold tabular-nums ${accent[tone]}`}>{value}</div>
      <div className="mt-1 text-sm text-slate-400">{label}</div>
      {hint && <div className="mt-1 text-xs text-slate-500">{hint}</div>}
    </div>
  );
}

export function Button({ variant = "primary", className = "", ...props }) {
  const styles = {
    primary: "bg-indigo-600 text-white hover:bg-indigo-500",
    ghost: "text-slate-300 hover:bg-slate-800",
    danger: "text-red-300 hover:bg-red-500/10",
    success: "bg-emerald-600 text-white hover:bg-emerald-500",
    subtle: "bg-slate-800 text-slate-200 hover:bg-slate-700",
  };
  return (
    <button
      {...props}
      className={`rounded-lg px-3 py-2 text-sm font-medium transition disabled:cursor-not-allowed disabled:opacity-50 ${styles[variant]} ${className}`}
    />
  );
}

export function Notice({ tone = "red", children }) {
  const styles = {
    red: "bg-red-500/10 text-red-300",
    amber: "bg-amber-500/10 text-amber-300",
    green: "bg-emerald-500/10 text-emerald-300",
  };
  return <div className={`rounded-lg px-3 py-2 text-sm ${styles[tone]}`}>{children}</div>;
}

export function Empty({ children }) {
  return <div className="rounded-xl border border-dashed border-slate-800 p-6 text-center text-sm text-slate-500">{children}</div>;
}

export const inputClass =
  "w-full rounded-lg border border-slate-700 bg-slate-800/70 px-3 py-2 text-sm text-slate-100 outline-none placeholder:text-slate-500 focus:border-indigo-500";

export function PageHeader({ title, subtitle, actions }) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">{title}</h1>
        {subtitle && <p className="mt-1 text-sm text-slate-400">{subtitle}</p>}
      </div>
      {actions}
    </div>
  );
}
