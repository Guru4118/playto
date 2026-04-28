import { usePayouts } from '../hooks/usePayouts.js';
import { formatPaise } from '../utils/formatPaise.js';

const badgeClass = {
  pending: 'bg-amber-500/20 text-amber-300 ring-1 ring-amber-500/40',
  processing: 'bg-sky-500/20 text-sky-300 ring-1 ring-sky-500/40',
  completed: 'bg-emerald-500/20 text-emerald-300 ring-1 ring-emerald-500/40',
  failed: 'bg-rose-500/20 text-rose-300 ring-1 ring-rose-500/40',
};

export default function PayoutTable() {
  const payouts = usePayouts(5000);

  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-6 shadow-lg">
      <h2 className="text-sm font-medium uppercase tracking-wide text-slate-400">
        Payouts
      </h2>
      <div className="mt-4 overflow-x-auto">
        <table className="min-w-full text-left text-sm">
          <thead className="text-slate-500">
            <tr>
              <th className="pb-2 pr-4 font-medium">ID</th>
              <th className="pb-2 pr-4 font-medium">Amount</th>
              <th className="pb-2 pr-4 font-medium">Status</th>
              <th className="pb-2 pr-4 font-medium">Bank</th>
              <th className="pb-2 font-medium">Created</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800">
            {payouts.map((p) => (
              <tr key={p.id} className="text-slate-200">
                <td className="py-2 pr-4 font-mono text-xs">{p.id}</td>
                <td className="py-2 pr-4">{formatPaise(p.amount_paise)}</td>
                <td className="py-2 pr-4">
                  <span
                    className={`inline-flex rounded-full px-2 py-0.5 text-xs font-medium capitalize ${badgeClass[p.status] || 'bg-slate-800 text-slate-300'}`}
                  >
                    {p.status}
                  </span>
                </td>
                <td className="py-2 pr-4 font-mono text-xs">{p.bank_account}</td>
                <td className="py-2 text-xs text-slate-400">
                  {p.created_at ? new Date(p.created_at).toLocaleString() : '—'}
                </td>
              </tr>
            ))}
            {payouts.length === 0 && (
              <tr>
                <td colSpan={5} className="py-6 text-center text-slate-500">
                  No payouts yet.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
