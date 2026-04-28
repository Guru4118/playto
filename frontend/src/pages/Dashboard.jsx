import { useCallback, useEffect, useState } from 'react';
import axios from 'axios';
import BalanceCard from '../components/BalanceCard.jsx';
import LedgerTable from '../components/LedgerTable.jsx';
import PayoutForm from '../components/PayoutForm.jsx';
import PayoutTable from '../components/PayoutTable.jsx';
import { useMerchantBalance } from '../hooks/useMerchantBalance.js';
import api from '../utils/api.js';

const tokenUrl = () => {
  const base = import.meta.env.VITE_API_URL || '/api/v1';
  return `${base.replace(/\/$/, '')}/auth/token/`;
};

export default function Dashboard() {
  const [token, setToken] = useState(() => localStorage.getItem('auth_token'));
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [loginError, setLoginError] = useState(null);
  const [merchant, setMerchant] = useState(null);
  const balance = useMerchantBalance(5000);

  const loadMerchant = useCallback(() => {
    if (!token) return;
    api
      .get('/merchants/me/')
      .then((r) => setMerchant(r.data))
      .catch(() => setMerchant(null));
  }, [token]);

  useEffect(() => {
    loadMerchant();
  }, [loadMerchant]);

  const handleLogin = async (e) => {
    e.preventDefault();
    setLoginError(null);
    try {
      const { data } = await axios.post(tokenUrl(), {
        username,
        password,
      });
      localStorage.setItem('auth_token', data.token);
      setToken(data.token);
      setPassword('');
    } catch (err) {
      setLoginError('Invalid credentials.');
    }
  };

  const handleLogout = () => {
    localStorage.removeItem('auth_token');
    setToken(null);
    setMerchant(null);
  };

  if (!token) {
    return (
      <div className="mx-auto flex min-h-screen max-w-md flex-col justify-center px-4">
        <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-8 shadow-xl">
          <h1 className="text-xl font-semibold text-white">Playto payouts</h1>
          <p className="mt-2 text-sm text-slate-400">
            Sign in with a seeded merchant email and password{' '}
            <code className="text-slate-300">testpass123</code>.
          </p>
          <form className="mt-6 space-y-4" onSubmit={handleLogin}>
            <label className="block text-sm text-slate-300">
              Email
              <input
                className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-slate-100 outline-none ring-emerald-500/40 focus:ring-2"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                autoComplete="username"
              />
            </label>
            <label className="block text-sm text-slate-300">
              Password
              <input
                type="password"
                className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-slate-100 outline-none ring-emerald-500/40 focus:ring-2"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                autoComplete="current-password"
              />
            </label>
            {loginError && <p className="text-sm text-rose-400">{loginError}</p>}
            <button
              type="submit"
              className="w-full rounded-lg bg-emerald-600 px-4 py-2 font-medium text-white hover:bg-emerald-500"
            >
              Sign in
            </button>
          </form>
        </div>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-6xl px-4 py-10">
      <header className="flex flex-wrap items-center justify-between gap-4 border-b border-slate-800 pb-6">
        <div>
          <h1 className="text-2xl font-semibold text-white">Merchant dashboard</h1>
          <p className="text-sm text-slate-400">
            {merchant?.name || 'Loading…'} · {merchant?.email}
          </p>
        </div>
        <button
          type="button"
          onClick={handleLogout}
          className="rounded-lg border border-slate-700 px-3 py-1.5 text-sm text-slate-300 hover:bg-slate-800"
        >
          Sign out
        </button>
      </header>

      <section className="mt-8 grid gap-6 lg:grid-cols-2">
        <BalanceCard
          ledgerBalance={balance?.ledger_balance ?? merchant?.ledger_balance}
          heldBalance={balance?.held_balance ?? merchant?.held_balance}
        />
        <PayoutForm onSuccess={loadMerchant} />
      </section>

      <section className="mt-10 space-y-10">
        <PayoutTable />
        <LedgerTable />
      </section>
    </div>
  );
}
