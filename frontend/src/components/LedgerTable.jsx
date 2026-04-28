import { useEffect, useState } from 'react';
import api from '../utils/api.js';
import { formatPaise } from '../utils/formatPaise.js';

export default function LedgerTable() {
  const [entries, setEntries] = useState([]);

  useEffect(() => {
    const load = () =>
      api.get('/ledger/').then((r) => setEntries(r.data));
    load();
    const id = setInterval(load, 5000);
    return () => clearInterval(id);
  }, []);

  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-6 shadow-lg">
      <h2 className="text-sm font-medium uppercase tracking-wide text-slate-400">
        Ledger
      </h2>
      <div className="mt-4 overflow-x-auto">
        <table className="min-w-full text-left text-sm">
          <thead className="text-slate-500">
            <tr>
              <th className="pb-2 pr-4 font-medium">Type</th>
              <th className="pb-2 pr-4 font-medium">Amount</th>
              <th className="pb-2 pr-4 font-medium">Description</th>
              <th className="pb-2 font-medium">Date</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800">
            {entries.map((e) => (
              <tr key={e.id} className="text-slate-200">
                <td className="py-2 pr-4 capitalize">{e.entry_type}</td>
                <td
                  className={`py-2 pr-4 font-medium ${e.amount >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}
                >
                  {formatPaise(e.amount)}
                </td>
                <td className="py-2 pr-4 text-slate-300">{e.description || '—'}</td>
                <td className="py-2 text-xs text-slate-400">
                  {e.created_at ? new Date(e.created_at).toLocaleString() : '—'}
                </td>
              </tr>
            ))}
            {entries.length === 0 && (
              <tr>
                <td colSpan={4} className="py-6 text-center text-slate-500">
                  No ledger entries.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
