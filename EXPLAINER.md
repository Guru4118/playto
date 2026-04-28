# EXPLAINER.md

## 1. The Ledger

**Balance query:**

```python
from django.db.models import Sum
from payout_engine.models import LedgerEntry

balance = LedgerEntry.objects.filter(merchant_id=merchant_id).aggregate(
    balance=Sum('amount')
)['balance'] or 0
```

Credits and reversals are stored as **positive** `amount`; successful settlements are stored as **negative** `amount` with `entry_type='debit'`. That keeps `SUM(amount)` the single source of truth for funds on-platform. All values are `BigIntegerField` paise — no floats or decimals in the database.

When a payout **completes**, a debit row is written in the same atomic transition as the status change so that leaving `processing` (which removes the amount from **held**) does not inflate **available** again.

---

## 2. The Lock

```python
with transaction.atomic():
    merchant_locked = Merchant.objects.select_for_update().get(id=merchant.id)
    ledger_balance = get_ledger_balance(merchant_locked.id)
    held = get_held_balance(merchant_locked.id)
    available = ledger_balance - held
    if available < amount_paise:
        raise InsufficientFundsError(...)
    Payout.objects.create(...)
```

`select_for_update()` issues `SELECT ... FOR UPDATE` on PostgreSQL. Concurrent requests for the same merchant block on that row until the prior transaction commits, so the aggregate balance and payout insert see a consistent snapshot. Thread-local locks would not protect multiple Gunicorn workers.

---

## 3. The Idempotency

The handler returns a stored `(response_body, status_code)` when `(merchant, key)` exists and `created_at` is within 24 hours.

The idempotency row is inserted in the **same** `transaction.atomic()` block as the payout row, with a **unique** constraint on `(merchant, key)`. If another request uses the same key while the first transaction is uncommitted, the second passes the pre-check, then raises `IntegrityError` on insert — mapped to **HTTP 409**. Rejected payouts (e.g. insufficient funds) also persist an idempotency row so retries replay the same error.

---

## 4. The State Machine

```python
LEGAL_TRANSITIONS = {
    'pending': ['processing'],
    'processing': ['completed', 'failed'],
    'completed': [],
    'failed': [],
}
```

`transition_payout()` loads the payout with `select_for_update()`, validates the edge, applies ledger side-effects (`reversal` on `failed`, `debit` on `completed`) inside the same `atomic()` block, then saves. No other code path updates `Payout.status` directly.

---

## 5. The AI Audit

**What AI suggested (pattern to avoid):**

```python
with transaction.atomic():
    merchant = Merchant.objects.get(id=merchant_id)  # no row lock
    balance = get_available_balance(merchant_id)
    if balance < amount_paise:
        raise InsufficientFundsError()
    Payout.objects.create(...)
```

**What was wrong:** Without `select_for_update()`, two workers can interleave reads, both observe sufficient balance, and both insert payouts.

**What we shipped:** `Merchant.objects.select_for_update().get(...)` inside the atomic block so the check-then-reserve sequence is serialized per merchant at the database.

**Second pitfall:** Calling `process_payout.delay()` inside `atomic()` can enqueue work before the payout row commits. The view always calls `.delay()` **after** `_create_payout_atomic()` returns (post-commit).
