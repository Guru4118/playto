import { formatPaise } from '../utils/formatPaise.js';

export default function BalanceCard({ ledgerBalance, heldBalance }) {
  if (ledgerBalance == null || heldBalance == null) {
    return (
      <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-6 text-slate-400">
        Loading balances…
      </div>
    );
  }

  const available = ledgerBalance - heldBalance;

  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-6 shadow-lg">
      <h2 className="text-sm font-medium uppercase tracking-wide text-slate-400">
        Balances
      </h2>
      <div className="mt-4 space-y-3">
        <div className="flex items-baseline justify-between gap-4">
          <span className="text-slate-300">Available</span>
          <span className="text-2xl font-semibold text-emerald-400">
            {formatPaise(available)}
          </span>
        </div>
        <div className="flex items-baseline justify-between gap-4 border-t border-slate-800 pt-3">
          <span className="text-sm text-slate-500">Held (pending / processing)</span>
          <span className="text-lg text-slate-300">{formatPaise(heldBalance)}</span>
        </div>
        <div className="flex items-baseline justify-between gap-4 text-xs text-slate-500">
          <span>Ledger total</span>
          <span>{formatPaise(ledgerBalance)}</span>
        </div>
      </div>
    </div>
  );
}
