import { useEffect, useState } from 'react';
import api from '../utils/api.js';

export function useMerchantBalance(intervalMs = 5000) {
  const [balance, setBalance] = useState(null);

  useEffect(() => {
    const fetchBalance = () =>
      api.get('/merchants/me/balance/').then((r) => setBalance(r.data));
    fetchBalance();
    const id = setInterval(fetchBalance, intervalMs);
    return () => clearInterval(id);
  }, [intervalMs]);

  return balance;
}
