import { useEffect, useState } from 'react';
import api from '../utils/api.js';

export function usePayouts(intervalMs = 5000) {
  const [payouts, setPayouts] = useState([]);

  useEffect(() => {
    const fetchPayouts = () =>
      api.get('/payouts/list/').then((r) => setPayouts(r.data));
    fetchPayouts();
    const id = setInterval(fetchPayouts, intervalMs);
    return () => clearInterval(id);
  }, [intervalMs]);

  return payouts;
}
