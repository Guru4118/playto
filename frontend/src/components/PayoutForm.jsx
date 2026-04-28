import { useEffect, useState } from 'react';
import { v4 as uuidv4 } from 'uuid';
import api from '../utils/api.js';

export default function PayoutForm({ onSuccess }) {
  const [accounts, setAccounts] = useState([]);
  const [selectedBankAccount, setSelectedBankAccount] = useState('');
  const [amountRupees, setAmountRupees] = useState('');
  const [loading, setLoading] = useState(false);
  const [message, setMessage] = useState(null);

  useEffect(() => {
    api
      .get('/merchants/me/bank-accounts/')
      .then((r) => {
        setAccounts(r.data);
        if (r.data[0]) setSelectedBankAccount(String(r.data[0].id));
      })
      .catch(() => setMessage({ type: 'error', text: 'Could not load bank accounts.' }));
  }, []);

  const handleSubmit = async () => {
    if (loading) return;
    setMessage(null);
    setLoading(true);

    const idempotencyKey = uuidv4();
    const rupees = parseFloat(amountRupees);
    if (Number.isNaN(rupees) || rupees <= 0) {
      setMessage({ type: 'error', text: 'Enter a valid amount in ₹.' });
      setLoading(false);
      return;
    }
    if (!selectedBankAccount) {
      setMessage({ type: 'error', text: 'Select a bank account.' });
      setLoading(false);
      return;
    }

    const amountPaise = Math.round(rupees * 100);

    try {
      await api.post(
        '/payouts/',
        {
          amount_paise: amountPaise,
          bank_account_id: Number(selectedBankAccount),
        },
        { headers: { 'Idempotency-Key': idempotencyKey } }
      );
      setMessage({ type: 'success', text: 'Payout requested.' });
      setAmountRupees('');
      onSuccess?.();
    } catch (err) {
      const detail =
        err.response?.data?.error ||
        err.response?.data?.detail ||
        err.message ||
        'Request failed';
      setMessage({ type: 'error', text: String(detail) });
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-6 shadow-lg">
      <h2 className="text-sm font-medium uppercase tracking-wide text-slate-400">
        Request payout
      </h2>
      <div className="mt-4 space-y-4">
        <label className="block text-sm text-slate-300">
          Amount (₹)
          <input
            type="number"
            min="0"
            step="0.01"
            value={amountRupees}
            onChange={(e) => setAmountRupees(e.target.value)}
            className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-slate-100 outline-none ring-emerald-500/40 focus:ring-2"
            placeholder="e.g. 150.50"
          />
        </label>
        <label className="block text-sm text-slate-300">
          Bank account
          <select
            value={selectedBankAccount}
            onChange={(e) => setSelectedBankAccount(e.target.value)}
            className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-slate-100 outline-none ring-emerald-500/40 focus:ring-2"
          >
            {accounts.map((a) => (
              <option key={a.id} value={a.id}>
                {a.account_holder_name} · ****{a.account_number.slice(-4)}
              </option>
            ))}
          </select>
        </label>
        {message && (
          <p
            className={
              message.type === 'success' ? 'text-emerald-400' : 'text-rose-400'
            }
          >
            {message.text}
          </p>
        )}
        <button
          type="button"
          onClick={handleSubmit}
          disabled={loading}
          className="w-full rounded-lg bg-emerald-600 px-4 py-2 font-medium text-white transition hover:bg-emerald-500 disabled:cursor-not-allowed disabled:opacity-60"
        >
          {loading ? 'Submitting…' : 'Request payout'}
        </button>
      </div>
    </div>
  );
}
