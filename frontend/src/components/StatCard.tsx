interface StatCardProps {
  label: string;
  value: string;
  sub?: string;
  tone?: "indigo" | "emerald" | "amber" | "rose" | "slate";
}

const tones: Record<string, string> = {
  indigo: "from-indigo-500/20 to-indigo-500/0 text-indigo-300",
  emerald: "from-emerald-500/20 to-emerald-500/0 text-emerald-300",
  amber: "from-amber-500/20 to-amber-500/0 text-amber-300",
  rose: "from-rose-500/20 to-rose-500/0 text-rose-300",
  slate: "from-slate-500/20 to-slate-500/0 text-slate-300",
};

export default function StatCard({ label, value, sub, tone = "indigo" }: StatCardProps) {
  return (
    <div className="relative overflow-hidden rounded-xl border border-slate-800 bg-slate-900/50 p-4">
      <div
        className={`pointer-events-none absolute inset-0 bg-gradient-to-br ${tones[tone]}`}
      />
      <div className="relative">
        <div className="text-[11px] font-medium uppercase tracking-widest text-slate-400">
          {label}
        </div>
        <div className="mt-2 text-2xl font-semibold text-white">{value}</div>
        {sub ? <div className="mt-1 text-xs text-slate-500">{sub}</div> : null}
      </div>
    </div>
  );
}
