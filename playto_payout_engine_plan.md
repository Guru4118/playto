# Playto Payout Engine — End-to-End Implementation Plan

> For the Playto Founding Engineer Challenge 2026.
> Read every section before writing a single line of code.
> Architecture decisions are graded harder than features.

---

## Table of Contents

1. [System Overview](#1-system-overview)
2. [Tech Stack and Tooling Decisions](#2-tech-stack-and-tooling-decisions)
3. [Phase 1 — Data Model and Ledger Foundation](#3-phase-1--data-model-and-ledger-foundation)
4. [Phase 2 — Payout Request API (Concurrency + Idempotency)](#4-phase-2--payout-request-api-concurrency--idempotency)
5. [Phase 3 — Celery Worker and State Machine](#5-phase-3--celery-worker-and-state-machine)
6. [Phase 4 — React Dashboard](#6-phase-4--react-dashboard)
7. [Phase 5 — Tests, Seed Script, Deployment](#7-phase-5--tests-seed-script-deployment)
8. [Phase 6 — EXPLAINER.md](#8-phase-6--explainermd)
9. [Risk Map and Common Failure Modes](#9-risk-map-and-common-failure-modes)
10. [Project Structure](#10-project-structure)
11. [Checklist Before Submission](#11-checklist-before-submission)

---

## 1. System Overview

Money flows in one direction: international customer pays USD → Playto collects → Playto pays merchant in INR. Your job is the **payout engine** in the middle.

### Core invariants (the judges will check these)

```
ledger_balance(merchant)  =  SUM(credits) - SUM(debits)  [from LedgerEntry]
available_balance         =  ledger_balance - held_balance
held_balance              =  SUM(amount_paise WHERE status IN ('pending','processing'))
available_balance         >= 0  at all times
```

If any of these break at any point in any concurrent scenario, the submission fails.

### Simplified data flow

```
POST /api/v1/payouts/
    │
    ├─► Check Idempotency-Key (return cached response if seen before)
    │
    ├─► SELECT FOR UPDATE merchant row
    │
    ├─► Compute available_balance (DB aggregate, not Python arithmetic)
    │
    ├─► Reject if amount > available_balance
    │
    ├─► Create Payout (status=pending) + Save IdempotencyKey  ← one atomic block
    │
    └─► Enqueue Celery task
            │
            ├─► transition: pending → processing
            │
            ├─► Simulate: 70% success / 20% fail / 10% hang
            │
            ├─► On success: transition processing → completed
            │
            └─► On failure: transition processing → failed
                            + credit funds back  ← same atomic block
```

---

## 2. Tech Stack and Tooling Decisions

| Layer | Choice | Why |
|---|---|---|
| Backend | Django 4.x + DRF | Required |
| Database | PostgreSQL | Required — `SELECT FOR UPDATE` row locking |
| Background jobs | Celery + Redis | Most mature, best Django integration |
| Frontend | React + Tailwind | Required |
| Deployment | Railway or Render | Free tier, supports Postgres + Redis + workers |
| Task beat | Celery Beat | Periodic retry monitor |

### Environment variables needed

```
DATABASE_URL
REDIS_URL
SECRET_KEY
DEBUG
ALLOWED_HOSTS
```

---

## 3. Phase 1 — Data Model and Ledger Foundation

**Time estimate: 2–3 hours**
**Risk level: CRITICAL — get this wrong and everything downstream breaks**

### 3.1 Django app structure

```
payout_engine/
    models/
        merchant.py
        ledger.py
        payout.py
        idempotency.py
    serializers/
    views/
    tasks.py
    state_machine.py
    admin.py
```

### 3.2 Models

#### Merchant

```python
# models/merchant.py
from django.db import models

class Merchant(models.Model):
    name = models.CharField(max_length=255)
    email = models.EmailField(unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name
```

#### BankAccount

```python
class BankAccount(models.Model):
    merchant = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name='bank_accounts')
    account_number = models.CharField(max_length=20)
    ifsc_code = models.CharField(max_length=11)
    account_holder_name = models.CharField(max_length=255)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
```

#### LedgerEntry — source of truth for all money

```python
# models/ledger.py
from django.db import models

class LedgerEntry(models.Model):
    ENTRY_TYPES = [
        ('credit', 'Credit'),        # customer payment in
        ('debit', 'Debit'),          # payout out
        ('reversal', 'Reversal'),    # failed payout returned
    ]

    merchant = models.ForeignKey('Merchant', on_delete=models.PROTECT, related_name='ledger_entries')
    # CRITICAL: BigIntegerField. Never DecimalField, never FloatField.
    # Positive = money in, Negative = money out
    amount = models.BigIntegerField()
    entry_type = models.CharField(max_length=10, choices=ENTRY_TYPES)
    payout = models.ForeignKey('Payout', on_delete=models.PROTECT, null=True, blank=True)
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['merchant', 'created_at']),
        ]
```

> **Why signed single amount column instead of separate credit/debit columns?**
> A single `amount` (positive = in, negative = out) makes the balance query a simple `SUM(amount)` with no conditional logic. This eliminates a class of bugs where credits and debits are summed separately and then subtracted — that approach requires two aggregates and is error-prone if either returns NULL.

#### Payout

```python
# models/payout.py
from django.db import models

class Payout(models.Model):
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('processing', 'Processing'),
        ('completed', 'Completed'),
        ('failed', 'Failed'),
    ]

    merchant = models.ForeignKey('Merchant', on_delete=models.PROTECT, related_name='payouts')
    bank_account = models.ForeignKey('BankAccount', on_delete=models.PROTECT)
    # CRITICAL: BigIntegerField. Paise as integer, always.
    amount_paise = models.BigIntegerField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    idempotency_key = models.UUIDField(null=True, blank=True)
    attempts = models.IntegerField(default=0)
    last_attempted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    failure_reason = models.TextField(blank=True)

    class Meta:
        indexes = [
            models.Index(fields=['merchant', 'status']),
            models.Index(fields=['status', 'last_attempted_at']),
        ]
```

#### IdempotencyKey

```python
# models/idempotency.py
from django.db import models

class IdempotencyKey(models.Model):
    merchant = models.ForeignKey('Merchant', on_delete=models.CASCADE)
    key = models.UUIDField()
    response_body = models.JSONField()
    status_code = models.IntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [('merchant', 'key')]
        # NOTE: No explicit indexes entry here.
        # PostgreSQL automatically creates a unique index for unique_together.
        # Adding a manual Index on the same columns would create a duplicate index
        # with extra write overhead on every insert.
```

### 3.3 Balance query helper — the canonical implementation

```python
# utils/balance.py
from django.db.models import Sum

def get_ledger_balance(merchant_id: int) -> int:
    """
    Returns the total balance from ledger entries in paise.
    Positive entries are credits. Negative entries are debits/reversals.
    This is the ONLY correct way to compute balance — never fetch rows and sum in Python.
    """
    from payout_engine.models import LedgerEntry
    result = LedgerEntry.objects.filter(
        merchant_id=merchant_id
    ).aggregate(balance=Sum('amount'))
    return result['balance'] or 0


def get_held_balance(merchant_id: int) -> int:
    """
    Returns the sum of amounts held in pending or processing payouts.
    These funds are reserved and not available for new withdrawals.
    """
    from payout_engine.models import Payout
    result = Payout.objects.filter(
        merchant_id=merchant_id,
        status__in=['pending', 'processing']
    ).aggregate(held=Sum('amount_paise'))
    return result['held'] or 0


def get_available_balance(merchant_id: int) -> int:
    """Available = ledger balance minus held funds."""
    return get_ledger_balance(merchant_id) - get_held_balance(merchant_id)
```

### 3.5 Exceptions module

Define all domain exceptions in one place. Never define them inside view or task files — that creates circular import paths.

```python
# payout_engine/exceptions.py

class InsufficientFundsError(Exception):
    """Raised when a payout request exceeds the merchant's available balance."""
    pass

class IllegalTransitionError(Exception):
    """Raised when a payout state transition violates the state machine rules."""
    pass
```

Import from here everywhere: views, state_machine, tasks, tests. Remove `InsufficientFundsError` from `views/payouts.py` and `IllegalTransitionError` from `state_machine.py`.

### 3.6 Phase 1 validation checklist

- [ ] `python manage.py makemigrations && python manage.py migrate` completes without errors
- [ ] Open Django shell: create a merchant, add 3 credit `LedgerEntry` rows (positive), run `get_ledger_balance()` — result matches manual sum
- [ ] Add a debit entry (negative amount): verify balance decreases correctly
- [ ] Confirm zero `FloatField` or `DecimalField` in all models using `grep -r "FloatField\|DecimalField" payout_engine/models/`
- [ ] `exceptions.py` exists with both `InsufficientFundsError` and `IllegalTransitionError`
- [ ] Seed script runs and creates 2–3 merchants with credit history

---

## 4. Phase 2 — Payout Request API (Concurrency + Idempotency)

**Time estimate: 3–4 hours**
**Risk level: CRITICAL — most candidates fail here**

### 4.1 The concurrency problem stated precisely

A merchant has ₹100 (10,000 paise). Two requests arrive simultaneously, each requesting ₹60.

Without locking:
- Request A reads balance: 10,000
- Request B reads balance: 10,000
- Request A sees 10,000 ≥ 6,000 → creates payout for 6,000
- Request B sees 10,000 ≥ 6,000 → creates payout for 6,000
- Both payouts created. Merchant is now overdrawn by ₹20.

With `SELECT FOR UPDATE`:
- Request A acquires row lock on merchant row
- Request B tries to acquire lock → **waits at the database level**
- Request A completes: creates payout for 6,000, commits, releases lock
- Request B acquires lock, reads held balance (now 6,000), available = 4,000
- Request B sees 4,000 < 6,000 → rejects cleanly

### 4.2 Payout creation view

```python
# views/payouts.py
import uuid
from django.db import transaction, IntegrityError
from django.utils import timezone
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from rest_framework.exceptions import ValidationError

from payout_engine.models import Merchant, Payout, IdempotencyKey, LedgerEntry, BankAccount
from payout_engine.utils.balance import get_ledger_balance, get_held_balance
from payout_engine.exceptions import InsufficientFundsError
from payout_engine.tasks import process_payout


class PayoutCreateView(APIView):

    def post(self, request):
        # Step 1: Extract and validate idempotency key
        raw_key = request.headers.get('Idempotency-Key')
        if not raw_key:
            return Response(
                {'error': 'Idempotency-Key header is required'},
                status=status.HTTP_400_BAD_REQUEST
            )
        try:
            idempotency_key = uuid.UUID(raw_key)
        except ValueError:
            return Response(
                {'error': 'Idempotency-Key must be a valid UUID'},
                status=status.HTTP_400_BAD_REQUEST
            )

        merchant = request.user.merchant  # adjust to your auth setup

        # Step 2: Check for existing idempotency key (within 24 hours)
        expiry = timezone.now() - timezone.timedelta(hours=24)
        existing = IdempotencyKey.objects.filter(
            merchant=merchant,
            key=idempotency_key,
            created_at__gte=expiry
        ).first()
        if existing:
            return Response(existing.response_body, status=existing.status_code)

        # Step 3: Validate request body
        amount_paise = request.data.get('amount_paise')
        bank_account_id = request.data.get('bank_account_id')

        if not amount_paise or not isinstance(amount_paise, int) or amount_paise <= 0:
            return Response(
                {'error': 'amount_paise must be a positive integer'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Step 4: Atomic block — lock, check, create
        try:
            payout = self._create_payout_atomic(
                merchant, amount_paise, bank_account_id, idempotency_key
            )
        except InsufficientFundsError as e:
            response_body = {'error': str(e)}
            response_status = status.HTTP_422_UNPROCESSABLE_ENTITY
            # Still save idempotency key for rejections
            self._save_idempotency_key(merchant, idempotency_key, response_body, response_status)
            return Response(response_body, status=response_status)
        except IntegrityError:
            # unique_together on IdempotencyKey fired — concurrent request with same key
            return Response(
                {'error': 'A request with this idempotency key is already in progress'},
                status=status.HTTP_409_CONFLICT
            )

        # Enqueue AFTER _create_payout_atomic returns — transaction is fully committed at this point.
        # Never enqueue inside the atomic block: the worker might start before the commit lands.
        process_payout.delay(payout.id)

        response_body = PayoutSerializer(payout).data
        response_status = status.HTTP_201_CREATED
        return Response(response_body, status=response_status)

    def _create_payout_atomic(self, merchant, amount_paise, bank_account_id, idempotency_key):
        with transaction.atomic():
            # CRITICAL: select_for_update() locks the merchant row.
            # No other transaction can read-modify-write this row until we commit.
            # This is the database primitive that prevents overdrafts.
            merchant_locked = Merchant.objects.select_for_update().get(id=merchant.id)

            # Compute balances INSIDE the locked transaction — DB aggregates, not Python
            ledger_balance = get_ledger_balance(merchant_locked.id)
            held = get_held_balance(merchant_locked.id)
            available = ledger_balance - held

            if available < amount_paise:
                raise InsufficientFundsError(
                    f"Insufficient funds. Available: {available} paise, Requested: {amount_paise} paise"
                )

            # Validate bank account belongs to this merchant and is active
            try:
                bank_account = BankAccount.objects.get(
                    id=bank_account_id, merchant=merchant_locked, is_active=True
                )
            except BankAccount.DoesNotExist:
                raise ValidationError("Invalid or inactive bank account")

            payout = Payout.objects.create(
                merchant=merchant_locked,
                amount_paise=amount_paise,
                bank_account=bank_account,
                status='pending',
                idempotency_key=idempotency_key
            )

            # Save idempotency record inside the same transaction
            IdempotencyKey.objects.create(
                merchant=merchant_locked,
                key=idempotency_key,
                response_body=PayoutSerializer(payout).data,
                status_code=201
            )

            # Return payout — transaction commits when this with-block exits
            return payout
        # NOTE: process_payout.delay() is called by the caller (post()) AFTER this
        # method returns — i.e., after the transaction has committed. Never call
        # .delay() inside the atomic block: the worker could start before the commit
        # lands and query a payout row that doesn't exist yet.

    def _save_idempotency_key(self, merchant, key, response_body, status_code):
        try:
            IdempotencyKey.objects.create(
                merchant=merchant,
                key=key,
                response_body=response_body,
                status_code=status_code
            )
        except IntegrityError:
            pass  # another concurrent request already saved it


> **Note:** `InsufficientFundsError` and `IllegalTransitionError` are both defined in `payout_engine/exceptions.py` and imported from there. Do not redefine them here.
```

> **Important:** Enqueue the Celery task only after the `transaction.atomic()` block exits. If you call `process_payout.delay()` inside the block, the worker might start processing before the commit lands — it will query a payout row that doesn't exist yet.

### 4.3 The idempotency race (in-flight problem)

If request A is inside `_create_payout_atomic` and request B arrives with the same key before A commits:

- B checks `IdempotencyKey` table → nothing found (A hasn't committed yet)
- B proceeds to `_create_payout_atomic`
- B tries to `IdempotencyKey.objects.create(...)` → `IntegrityError` from `unique_together`
- B catches `IntegrityError` → returns HTTP 409 "request in progress"

This is correct. The client should retry after a short delay.

### 4.4 API endpoints

```
GET  /api/v1/merchants/me/          → merchant profile + balances
GET  /api/v1/merchants/me/balance/  → { ledger_balance, held_balance, available_balance }
POST /api/v1/payouts/               → create payout (requires Idempotency-Key header)
GET  /api/v1/payouts/               → list payouts for merchant
GET  /api/v1/payouts/{id}/          → single payout detail
GET  /api/v1/ledger/                → ledger entries for merchant
```

### 4.5 Phase 2 validation checklist

- [ ] `POST /api/v1/payouts/` without `Idempotency-Key` header → HTTP 400
- [ ] `POST /api/v1/payouts/` with malformed UUID → HTTP 400
- [ ] `POST /api/v1/payouts/` requesting more than available → HTTP 422
- [ ] Two simultaneous requests for same merchant, both requesting more than half the balance: **exactly one** returns 201, **exactly one** returns 422
- [ ] `Payout.objects.count()` after concurrent test → exactly 1
- [ ] Two requests with same `Idempotency-Key`: identical response body and status code, `Payout.objects.count()` → 1
- [ ] `GET /api/v1/merchants/me/balance/` shows available balance decreased after a pending payout
- [ ] Confirm `select_for_update()` is present — `grep -n "select_for_update" views/payouts.py`

---

## 5. Phase 3 — Celery Worker and State Machine

**Time estimate: 2–3 hours**

### 5.1 State machine

```python
# state_machine.py
from django.db import transaction
from django.utils import timezone
from payout_engine.models import Payout, LedgerEntry

LEGAL_TRANSITIONS = {
    'pending':    ['processing'],
    'processing': ['completed', 'failed'],
    'completed':  [],   # terminal — no transitions allowed
    'failed':     [],   # terminal — no transitions allowed
}


class IllegalTransitionError(Exception):
    pass


def transition_payout(payout_id: int, new_status: str) -> Payout:
    """
    Transitions a payout to a new status.
    - Validates the transition is legal before writing.
    - For 'failed': returns held funds to merchant atomically in the same transaction.
    - For 'completed': marks completion timestamp.
    Both the status update and the fund return happen in one atomic block.
    A crash between them is impossible — either both happen or neither does.
    """
    with transaction.atomic():
        # Lock the payout row — prevent concurrent state changes
        payout = Payout.objects.select_for_update().get(id=payout_id)

        allowed = LEGAL_TRANSITIONS.get(payout.status, [])
        if new_status not in allowed:
            raise IllegalTransitionError(
                f"Transition '{payout.status}' → '{new_status}' is not permitted. "
                f"Allowed from '{payout.status}': {allowed}"
            )

        payout.status = new_status

        if new_status == 'failed':
            # Return funds atomically with the status change.
            # CRITICAL: This LedgerEntry.create() is inside the same transaction.atomic() block.
            # If this block rolls back, both the status change AND the fund return roll back together.
            # This is what "atomic with the state transition" means.
            LedgerEntry.objects.create(
                merchant=payout.merchant,
                amount=payout.amount_paise,   # positive = credit back to merchant
                entry_type='reversal',
                payout=payout,
                description=f'Reversal for failed payout #{payout.id}'
            )

        if new_status == 'completed':
            payout.completed_at = timezone.now()

        payout.last_attempted_at = timezone.now()
        payout.save()

    return payout
```

### 5.2 Celery task

```python
# tasks.py
import random
import time
import logging

from celery import shared_task
from django.utils import timezone

from payout_engine.state_machine import transition_payout, IllegalTransitionError

logger = logging.getLogger(__name__)


@shared_task(bind=True, max_retries=0)  # retries handled manually via beat
def process_payout(self, payout_id: int):
    """
    Main payout processor.
    Simulates bank settlement:
      - 70% success
      - 20% failure
      - 10% hang (stays in processing — retry monitor handles these)
    """
    logger.info(f"Processing payout {payout_id}")

    try:
        transition_payout(payout_id, 'processing')
    except IllegalTransitionError as e:
        logger.warning(f"Cannot transition payout {payout_id} to processing: {e}")
        return

    outcome = random.choices(
        population=['success', 'failure', 'hang'],
        weights=[70, 20, 10],
        k=1
    )[0]

    logger.info(f"Payout {payout_id} outcome: {outcome}")

    if outcome == 'hang':
        # Do not transition — leave in 'processing'
        # The retry monitor (check_stuck_payouts beat task) will pick this up after 30s
        logger.warning(f"Payout {payout_id} hanging in processing state")
        return

    # Simulate bank latency
    time.sleep(random.uniform(0.3, 1.5))

    if outcome == 'success':
        transition_payout(payout_id, 'completed')
        logger.info(f"Payout {payout_id} completed successfully")
    else:
        transition_payout(payout_id, 'failed')
        logger.info(f"Payout {payout_id} failed — funds returned to merchant")
```

### 5.3 Retry monitor (Celery beat task)

```python
@shared_task
def check_stuck_payouts():
    """
    Runs every 15 seconds via Celery Beat.
    Finds payouts stuck in 'processing' for more than 30 seconds.
    - If attempts >= 3: mark as failed, return funds via transition_payout (has its own atomic+lock)
    - If attempts < 3: increment attempts and requeue with exponential backoff

    IMPORTANT: We collect IDs first (outside any lock), then handle each one independently.
    This avoids the nested-transaction problem of calling transition_payout (which opens its
    own transaction.atomic + select_for_update) inside an outer atomic loop that already
    holds select_for_update locks on those same rows.
    """
    from payout_engine.models import Payout

    threshold = timezone.now() - timedelta(seconds=30)

    # Step 1: Collect stuck payout IDs — read-only, no lock held
    stuck = list(Payout.objects.filter(
        status='processing',
        last_attempted_at__lt=threshold
    ).values_list('id', 'attempts'))

    # Step 2: Handle each payout independently with its own transaction
    for payout_id, attempts in stuck:
        if attempts >= 3:
            logger.warning(f"Payout {payout_id} exceeded max retries — marking failed")
            try:
                transition_payout(payout_id, 'failed')  # has its own atomic() + select_for_update
            except IllegalTransitionError:
                pass  # already transitioned by another worker — safe to ignore
        else:
            backoff_seconds = 5 * (2 ** attempts)  # attempt 0→5s, 1→10s, 2→20s
            with transaction.atomic():
                # skip_locked=True: if another beat worker already grabbed this row, skip it
                updated = Payout.objects.select_for_update(skip_locked=True).filter(
                    id=payout_id,
                    status='processing'   # re-check status under the lock
                ).update(
                    attempts=attempts + 1,
                    last_attempted_at=timezone.now()
                )
                if updated:
                    logger.info(
                        f"Retrying payout {payout_id} (attempt {attempts + 1}) "
                        f"in {backoff_seconds}s"
                    )
                    process_payout.apply_async(args=[payout_id], countdown=backoff_seconds)
```

### 5.4 Celery configuration

```python
# settings.py additions
CELERY_BROKER_URL = env('REDIS_URL', default='redis://localhost:6379/0')
CELERY_RESULT_BACKEND = env('REDIS_URL', default='redis://localhost:6379/0')
CELERY_ACCEPT_CONTENT = ['json']
CELERY_TASK_SERIALIZER = 'json'
CELERY_RESULT_SERIALIZER = 'json'
CELERY_TIMEZONE = 'UTC'

CELERY_BEAT_SCHEDULE = {
    'check-stuck-payouts': {
        'task': 'payout_engine.tasks.check_stuck_payouts',
        'schedule': 15.0,  # every 15 seconds
    },
}
```

### 5.5 Phase 3 validation checklist

- [ ] Create a payout in `pending` state, call `process_payout.delay(id)`, verify it ends in `completed` or `failed`
- [ ] After a `failed` transition, run `get_ledger_balance(merchant_id)` — verify it increased by the payout amount
- [ ] Call `transition_payout(id, 'completed')` on an already-completed payout → `IllegalTransitionError`
- [ ] Call `transition_payout(id, 'pending')` on a failed payout → `IllegalTransitionError`
- [ ] Call `transition_payout(id, 'failed')` on a completed payout → `IllegalTransitionError`
- [ ] Manually set a payout to `processing` with `last_attempted_at = now() - 2 minutes`, run `check_stuck_payouts()` — verify it retries or fails
- [ ] After 3 retries, verify payout moves to `failed` and funds return
- [ ] Verify the ledger invariant: `get_ledger_balance(id) - get_held_balance(id) >= 0` after every state transition

---

## 6. Phase 4 — React Dashboard

**Time estimate: 2 hours**

### 6.1 Component structure

```
src/
  components/
    BalanceCard.jsx         → available + held balance display
    PayoutForm.jsx          → amount input + bank account selector + submit
    PayoutTable.jsx         → payout history with live status
    LedgerTable.jsx         → recent credits and debits
  hooks/
    useMerchantBalance.js   → polling hook for balance
    usePayouts.js           → polling hook for payout list
  utils/
    formatPaise.js          → paise → ₹ display
    api.js                  → axios instance with auth headers
  pages/
    Dashboard.jsx           → assembles all components
```

### 6.2 Key frontend rules

**Always display two balance numbers:**
```jsx
// BalanceCard.jsx
function BalanceCard({ ledgerBalance, heldBalance }) {
  const available = ledgerBalance - heldBalance;
  return (
    <div>
      <div>
        <span>Available</span>
        <span>{formatPaise(available)}</span>
      </div>
      <div>
        <span>Held (pending/processing payouts)</span>
        <span>{formatPaise(heldBalance)}</span>
      </div>
    </div>
  );
}
```

**Format paise correctly:**
```js
// utils/formatPaise.js
export function formatPaise(paise) {
  const rupees = paise / 100;
  return new Intl.NumberFormat('en-IN', {
    style: 'currency',
    currency: 'INR',
    minimumFractionDigits: 2,
  }).format(rupees);
}
```

**Idempotency key per submission, not per page load:**
```jsx
// PayoutForm.jsx
import { v4 as uuidv4 } from 'uuid';

function PayoutForm({ onSuccess }) {
  const [loading, setLoading] = useState(false);
  const [amountRupees, setAmountRupees] = useState('');

  const handleSubmit = async () => {
    if (loading) return;
    setLoading(true);

    const idempotencyKey = uuidv4();  // fresh UUID per submission attempt

    try {
      const response = await api.post('/api/v1/payouts/', {
        amount_paise: Math.round(parseFloat(amountRupees) * 100),
        bank_account_id: selectedBankAccount,
      }, {
        headers: { 'Idempotency-Key': idempotencyKey }
      });
      onSuccess(response.data);
    } catch (err) {
      // show error
    } finally {
      setLoading(false);
    }
  };

  return (
    <div>
      <input
        type="number"
        value={amountRupees}
        onChange={e => setAmountRupees(e.target.value)}
        placeholder="Amount in ₹"
      />
      <button onClick={handleSubmit} disabled={loading}>
        {loading ? 'Submitting...' : 'Request Payout'}
      </button>
    </div>
  );
}
```

**Live status updates via polling:**
```js
// hooks/usePayouts.js
import { useState, useEffect } from 'react';
import api from '../utils/api';

export function usePayouts(intervalMs = 5000) {
  const [payouts, setPayouts] = useState([]);

  useEffect(() => {
    const fetch = () => api.get('/api/v1/payouts/').then(r => setPayouts(r.data));
    fetch();
    const id = setInterval(fetch, intervalMs);
    return () => clearInterval(id);
  }, [intervalMs]);

  return payouts;
}
```

> SSE or WebSockets are not necessary. Polling every 5 seconds is simple, correct, and honest. Do not over-engineer this.

### 6.3 Payout status badge colours

| Status | Colour |
|---|---|
| pending | yellow |
| processing | blue |
| completed | green |
| failed | red |

### 6.4 Phase 4 validation checklist

- [ ] Submit a payout — held balance updates without page refresh
- [ ] Check network tab — all `amount_paise` values are integers, never floats or strings with decimal points
- [ ] Submit button is disabled while request is in flight
- [ ] Payout table shows correct status colours
- [ ] After worker processes a payout, status updates within 10 seconds (two poll cycles)
- [ ] Available balance and held balance always sum correctly with ledger balance

---

## 7. Phase 5 — Tests, Seed Script, Deployment

**Time estimate: 2–3 hours**

### 7.1 Concurrency test

```python
# tests/test_concurrency.py
import threading
import pytest
from uuid import uuid4
from django.test import TestCase, Client
from payout_engine.models import Merchant, Payout, LedgerEntry, BankAccount
from payout_engine.utils.balance import get_ledger_balance, get_held_balance


@pytest.mark.django_db(transaction=True)  # transaction=True is required for SELECT FOR UPDATE tests
class TestConcurrentPayouts(TestCase):

    def setUp(self):
        self.merchant = Merchant.objects.create(name='Test Merchant', email='test@example.com')
        self.bank = BankAccount.objects.create(
            merchant=self.merchant,
            account_number='1234567890',
            ifsc_code='HDFC0001234',
            account_holder_name='Test Merchant'
        )
        # Seed 10,000 paise = ₹100
        LedgerEntry.objects.create(
            merchant=self.merchant,
            amount=10000,
            entry_type='credit',
            description='Initial credit'
        )

    def test_two_concurrent_60_rupee_requests_only_one_succeeds(self):
        """
        Merchant has ₹100. Two simultaneous ₹60 requests.
        Exactly one must succeed. Exactly one must fail.
        No overdraft. Exactly one Payout row.
        """
        results = []
        lock = threading.Lock()

        def attempt_payout():
            thread_client = Client()  # CRITICAL: one Client per thread — Django Client is not thread-safe
            response = thread_client.post(
                '/api/v1/payouts/',
                data={'amount_paise': 6000, 'bank_account_id': self.bank.id},
                content_type='application/json',
                HTTP_IDEMPOTENCY_KEY=str(uuid4()),
            )
            with lock:
                results.append(response.status_code)

        threads = [threading.Thread(target=attempt_payout) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert sorted(results) == [201, 422], f"Expected [201, 422], got {sorted(results)}"
        assert Payout.objects.count() == 1, "Expected exactly 1 payout row"

        # Verify ledger invariant — balance must never go negative
        ledger = get_ledger_balance(self.merchant.id)
        held = get_held_balance(self.merchant.id)
        available = ledger - held
        assert available >= 0, f"Available balance is negative: {available}"
```

### 7.2 Idempotency test

```python
# tests/test_idempotency.py
import pytest
from uuid import uuid4
from django.test import TestCase, Client
from payout_engine.models import Merchant, Payout, LedgerEntry, BankAccount


@pytest.mark.django_db(transaction=True)
class TestIdempotency(TestCase):

    def setUp(self):
        self.merchant = Merchant.objects.create(name='Idem Merchant', email='idem@example.com')
        self.bank = BankAccount.objects.create(
            merchant=self.merchant,
            account_number='9876543210',
            ifsc_code='ICIC0005678',
            account_holder_name='Idem Merchant'
        )
        LedgerEntry.objects.create(merchant=self.merchant, amount=50000, entry_type='credit')

    def test_same_idempotency_key_returns_identical_response(self):
        key = str(uuid4())
        payload = {'amount_paise': 5000, 'bank_account_id': self.bank.id}

        resp1 = self._post_payout(payload, key)
        resp2 = self._post_payout(payload, key)

        assert resp1.status_code == resp2.status_code == 201
        assert resp1.json() == resp2.json(), "Responses should be identical for same idempotency key"
        assert Payout.objects.count() == 1, "Only one payout should exist"

    def test_different_keys_create_separate_payouts(self):
        payload = {'amount_paise': 5000, 'bank_account_id': self.bank.id}

        resp1 = self._post_payout(payload, str(uuid4()))
        resp2 = self._post_payout(payload, str(uuid4()))

        assert resp1.status_code == resp2.status_code == 201
        assert Payout.objects.count() == 2

    def test_expired_key_creates_new_payout(self):
        from django.utils import timezone
        from datetime import timedelta
        from payout_engine.models import IdempotencyKey

        key = str(uuid4())
        payload = {'amount_paise': 2000, 'bank_account_id': self.bank.id}

        resp1 = self._post_payout(payload, key)
        assert resp1.status_code == 201

        # Manually expire the key
        IdempotencyKey.objects.filter(merchant=self.merchant, key=key).update(
            created_at=timezone.now() - timedelta(hours=25)
        )

        resp2 = self._post_payout(payload, key)
        assert resp2.status_code == 201
        assert Payout.objects.count() == 2  # new payout created

    def _post_payout(self, payload, key):
        client = Client()
        return client.post(
            '/api/v1/payouts/',
            data=payload,
            content_type='application/json',
            HTTP_IDEMPOTENCY_KEY=key,
        )
```

### 7.3 State machine test

```python
# tests/test_state_machine.py
import pytest
from payout_engine.state_machine import transition_payout, IllegalTransitionError
from payout_engine.models import Merchant, Payout, LedgerEntry, BankAccount


@pytest.mark.django_db(transaction=True)
class TestStateMachine(TestCase):

    def setUp(self):
        self.merchant = Merchant.objects.create(name='SM Merchant', email='sm@example.com')
        self.bank = BankAccount.objects.create(
            merchant=self.merchant, account_number='1111', ifsc_code='TEST0001', account_holder_name='SM'
        )
        LedgerEntry.objects.create(merchant=self.merchant, amount=100000, entry_type='credit')

    def _make_payout(self, status='pending'):
        return Payout.objects.create(
            merchant=self.merchant, bank_account=self.bank,
            amount_paise=1000, status=status
        )

    def test_legal_transitions(self):
        p = self._make_payout('pending')
        transition_payout(p.id, 'processing')
        p.refresh_from_db()
        assert p.status == 'processing'

        transition_payout(p.id, 'completed')
        p.refresh_from_db()
        assert p.status == 'completed'

    def test_failed_returns_funds_atomically(self):
        from payout_engine.utils.balance import get_ledger_balance
        initial_balance = get_ledger_balance(self.merchant.id)

        p = self._make_payout('processing')
        transition_payout(p.id, 'failed')

        final_balance = get_ledger_balance(self.merchant.id)
        assert final_balance == initial_balance + p.amount_paise

    def test_illegal_transition_completed_to_pending(self):
        p = self._make_payout('completed')
        with pytest.raises(IllegalTransitionError):
            transition_payout(p.id, 'pending')

    def test_illegal_transition_failed_to_completed(self):
        p = self._make_payout('failed')
        with pytest.raises(IllegalTransitionError):
            transition_payout(p.id, 'completed')

    def test_terminal_states_accept_no_transitions(self):
        for terminal in ['completed', 'failed']:
            for any_status in ['pending', 'processing', 'completed', 'failed']:
                p = self._make_payout(terminal)
                with pytest.raises(IllegalTransitionError):
                    transition_payout(p.id, any_status)
```

### 7.4 Seed script

```python
# management/commands/seed_merchants.py
from django.core.management.base import BaseCommand
from django.utils import timezone
from payout_engine.models import Merchant, BankAccount, LedgerEntry, Payout


class Command(BaseCommand):
    help = 'Seed 3 merchants with credit history and sample payouts'

    def handle(self, *args, **kwargs):
        merchants_data = [
            {
                'name': 'Acme Digital Agency',
                'email': 'acme@example.com',
                'credits': [50000, 75000, 30000],   # paise
            },
            {
                'name': 'Riya Freelance Studio',
                'email': 'riya@example.com',
                'credits': [120000, 80000],
            },
            {
                'name': 'Nexus SaaS Co',
                'email': 'nexus@example.com',
                'credits': [200000, 150000, 50000],
            },
        ]

        for data in merchants_data:
            merchant, created = Merchant.objects.get_or_create(
                email=data['email'],
                defaults={'name': data['name']}
            )
            if not created:
                self.stdout.write(f'Merchant {data["name"]} already exists, skipping...')
                continue

            bank = BankAccount.objects.create(
                merchant=merchant,
                account_number=f'10000000{merchant.id:04d}',
                ifsc_code='HDFC0001234',
                account_holder_name=data['name']
            )

            for amount in data['credits']:
                LedgerEntry.objects.create(
                    merchant=merchant,
                    amount=amount,
                    entry_type='credit',
                    description='Simulated customer payment'
                )

            self.stdout.write(self.style.SUCCESS(
                f'Created merchant: {merchant.name} with balance ₹{sum(data["credits"]) / 100:.2f}'
            ))

        self.stdout.write(self.style.SUCCESS('Seeding complete.'))
```

Run with: `python manage.py seed_merchants`

### 7.5 Deployment (Railway or Render)

**Railway — recommended for simplicity**

1. `railway login && railway init`
2. Add PostgreSQL and Redis plugins from the Railway dashboard
3. Set environment variables: `DATABASE_URL` (auto-set by Railway), `REDIS_URL` (auto-set), `SECRET_KEY`, `DEBUG=False`, `ALLOWED_HOSTS`
4. Create a `Procfile`:

```
web: gunicorn playto.wsgi --workers 2 --bind 0.0.0.0:$PORT
worker: celery -A playto worker --loglevel=info
beat: celery -A playto beat --loglevel=info
```

5. `railway up`
6. `railway run python manage.py migrate`
7. `railway run python manage.py seed_merchants`

**docker-compose.yml (optional bonus, strongly recommended for local dev)**

```yaml
version: '3.9'

services:
  db:
    image: postgres:15
    environment:
      POSTGRES_DB: playto
      POSTGRES_USER: playto
      POSTGRES_PASSWORD: playto
    ports:
      - "5432:5432"

  redis:
    image: redis:7-alpine
    ports:
      - "6379:6379"

  web:
    build: .
    command: python manage.py runserver 0.0.0.0:8000
    volumes:
      - .:/app
    ports:
      - "8000:8000"
    depends_on:
      - db
      - redis
    env_file:
      - .env

  worker:
    build: .
    command: celery -A playto worker --loglevel=info
    volumes:
      - .:/app
    depends_on:
      - db
      - redis
    env_file:
      - .env

  beat:
    build: .
    command: celery -A playto beat --loglevel=info
    volumes:
      - .:/app
    depends_on:
      - db
      - redis
    env_file:
      - .env
```

### 7.6 Phase 5 validation checklist

- [ ] `pytest tests/test_concurrency.py` passes
- [ ] `pytest tests/test_idempotency.py` passes
- [ ] `pytest tests/test_state_machine.py` passes
- [ ] `python manage.py seed_merchants` runs cleanly and shows 3 merchants
- [ ] Live deployment URL returns 200 on `/api/v1/merchants/me/`
- [ ] Deployed seed data is visible in the dashboard

---

## 8. Phase 6 — EXPLAINER.md

**Time estimate: 1 hour**
**This is where most candidates get filtered out. Answer precisely. No waffle.**

### Template

```markdown
# EXPLAINER.md

## 1. The Ledger

**Balance query:**

```python
from django.db.models import Sum
balance = LedgerEntry.objects.filter(merchant_id=merchant_id).aggregate(
    balance=Sum('amount')
)['balance'] or 0
```

I modelled credits and debits as a single signed `amount` column (positive = money in,
negative = money out) rather than two separate columns. This makes the balance query a
simple `SUM(amount)` with no conditional logic, eliminates NULLs from two-aggregate approaches,
and means the ledger invariant is expressible as a single assertion.
All amounts stored as `BigIntegerField` in paise. No floats, no decimals.

---

## 2. The Lock

```python
with transaction.atomic():
    merchant = Merchant.objects.select_for_update().get(id=merchant_id)
    available = get_ledger_balance(merchant_id) - get_held_balance(merchant_id)
    if available < amount_paise:
        raise InsufficientFundsError(...)
    Payout.objects.create(...)
```

`select_for_update()` maps to PostgreSQL's `SELECT ... FOR UPDATE`. It acquires a
row-level write lock on the merchant row for the duration of the transaction. Any
other transaction attempting to lock the same row blocks at the database until
the first transaction commits or rolls back. This makes the check-then-deduct
sequence atomic at the database level — not at the Python level, not at the
Redis level.

Python-level locks (threading.Lock) do not work across multiple Gunicorn workers
or multiple server instances. `select_for_update()` does.

---

## 3. The Idempotency

On every POST request I query `IdempotencyKey` for `(merchant, key)` before
any processing. If a record exists and was created within 24 hours, I return
`stored.response_body` with `stored.status_code` immediately.

The `(merchant, key)` pair has a `unique_together` constraint in PostgreSQL.
The idempotency record is saved inside the same `transaction.atomic()` block
as the payout creation. This means the record only exists if the payout exists.

If a first request is in flight (transaction not yet committed) and a second
request arrives with the same key, the second request will not find the record
in the DB yet. It proceeds to the `IdempotencyKey.objects.create()` call and
hits an `IntegrityError` from the `unique_together` constraint. I catch this
and return HTTP 409.

---

## 4. The State Machine

```python
LEGAL_TRANSITIONS = {
    'pending':    ['processing'],
    'processing': ['completed', 'failed'],
    'completed':  [],
    'failed':     [],
}

def transition_payout(payout_id, new_status):
    with transaction.atomic():
        payout = Payout.objects.select_for_update().get(id=payout_id)
        if new_status not in LEGAL_TRANSITIONS[payout.status]:
            raise IllegalTransitionError(...)
```

The guard is in `transition_payout()` in `state_machine.py`. Every status
change anywhere in the codebase goes through this function — there is no
direct `payout.status = x; payout.save()` anywhere. `completed` and `failed`
map to empty lists, so any transition from a terminal state raises
`IllegalTransitionError` before writing.

---

## 5. The AI Audit

**What AI gave me:**

```python
# AI suggestion — looks correct, is not
with transaction.atomic():
    merchant = Merchant.objects.get(id=merchant_id)  # ← no lock
    balance = get_available_balance(merchant_id)
    if balance < amount_paise:
        raise InsufficientFundsError()
    payout = Payout.objects.create(...)
```

**What I caught:**

The `Merchant.objects.get()` call does not acquire a lock. Two concurrent
transactions can both reach the balance check simultaneously, both see
sufficient funds, and both create payouts — an overdraft. The `transaction.atomic()`
wrapper prevents partial writes but does not prevent concurrent reads.

**What I replaced it with:**

```python
merchant = Merchant.objects.select_for_update().get(id=merchant_id)
```

`select_for_update()` maps to `SELECT ... FOR UPDATE` in PostgreSQL. The
second concurrent transaction blocks at this line until the first commits.
By the time the second transaction reads the balance, the first payout is
already created and reflected in `get_held_balance()`.
```

---

## 9. Risk Map and Common Failure Modes

| Risk | Where it appears | Symptom | Fix |
|---|---|---|---|
| Missing `select_for_update()` | Phase 2, payout creation | Balance goes negative under load | Add lock on merchant row inside `atomic()` |
| Fund return outside `atomic()` | Phase 3, failed transition | Crash between status update and reversal leaves funds in limbo | `LedgerEntry.create()` inside same `transaction.atomic()` as status change |
| Idempotency check outside transaction | Phase 2 | Two concurrent same-key requests both create payouts | Check + create inside single `atomic()`, catch `IntegrityError` |
| Balance stored on Merchant model | Phase 1 | Balance drifts from actual ledger entries | Never store balance; always compute from `SUM(amount)` |
| `FloatField` for money | Phase 1 | Rounding errors at large amounts | `BigIntegerField` only |
| `task.delay()` inside `atomic()` | Phase 2 | Worker starts before commit, queries non-existent payout | Enqueue after `atomic()` block exits |
| No `skip_locked=True` on beat task | Phase 3 | Two beat workers double-retry same stuck payout | Add `skip_locked=True` to `select_for_update()` in beat task |
| Python arithmetic on fetched rows | Phase 1/2 | Aggregation bugs, NULL handling errors | Use `Sum()` at DB level, `or 0` for NULL |
| State change without lock | Phase 3 | Two workers both transition same payout | `select_for_update()` in `transition_payout()` |
| `DecimalField` "for safety" | Phase 1 | Slower, unnecessary — AI often suggests this | `BigIntegerField` in paise, format in display layer |

---

## 10. Project Structure

```
playto/                          ← Django project root
│
├── playto/
│   ├── settings.py
│   ├── urls.py
│   ├── celery.py
│   └── wsgi.py
│
├── payout_engine/               ← main app
│   ├── models/
│   │   ├── __init__.py
│   │   ├── merchant.py
│   │   ├── ledger.py
│   │   ├── payout.py
│   │   └── idempotency.py
│   ├── views/
│   │   ├── payouts.py
│   │   ├── merchants.py
│   │   └── ledger.py
│   ├── serializers/
│   │   ├── payout.py
│   │   └── merchant.py
│   ├── utils/
│   │   └── balance.py
│   ├── state_machine.py
│   ├── tasks.py
│   ├── urls.py
│   └── management/
│       └── commands/
│           └── seed_merchants.py
│
├── tests/
│   ├── test_concurrency.py
│   ├── test_idempotency.py
│   └── test_state_machine.py
│
├── frontend/                    ← React app (Vite or CRA)
│   ├── src/
│   │   ├── components/
│   │   ├── hooks/
│   │   ├── utils/
│   │   └── pages/
│   └── package.json
│
├── docker-compose.yml
├── Procfile
├── requirements.txt
├── README.md
└── EXPLAINER.md
```

---

## 11. Checklist Before Submission

### Data integrity
- [ ] Zero `FloatField` or `DecimalField` in models (`grep -r "FloatField\|DecimalField" .`)
- [ ] Balance always computed via `SUM(amount)` query — no stored balance column
- [ ] `held_balance + available_balance == ledger_balance` at all times

### Concurrency
- [ ] `select_for_update()` present on merchant row in payout creation
- [ ] `select_for_update()` present in `transition_payout()`
- [ ] `skip_locked=True` in beat retry monitor
- [ ] Concurrent test passes reliably (run 5 times to confirm)

### Idempotency
- [ ] `Idempotency-Key` header required — 400 if missing
- [ ] Same key + same merchant → identical response
- [ ] Keys expire after 24 hours
- [ ] Keys scoped per merchant (key `abc` for merchant A ≠ key `abc` for merchant B)
- [ ] In-flight duplicate handled with `IntegrityError` → HTTP 409

### State machine
- [ ] All transitions go through `transition_payout()` — no direct `.save()` on status
- [ ] `completed` and `failed` are terminal — no transitions allowed from them
- [ ] Fund return on `failed` is inside the same `transaction.atomic()` block as the status change

### Celery
- [ ] Worker is a real Celery worker — not `task.delay()` called synchronously in tests
- [ ] Retry monitor runs every 15 seconds via Celery Beat
- [ ] Max 3 retry attempts with exponential backoff (5s, 10s, 20s)
- [ ] Hung payouts (processing > 30s) move to `failed` after max retries

### Frontend
- [ ] Available balance and held balance both displayed
- [ ] Payout form disabled during submission
- [ ] Amounts sent as integers (paise) over the wire
- [ ] Status updates without page reload (polling)

### Deployment
- [ ] Live URL accessible
- [ ] Seed data visible
- [ ] Background worker running (verify by creating a payout and watching it process)
- [ ] `README.md` has local setup instructions and deployed URL

### EXPLAINER.md
- [ ] Balance query pasted verbatim
- [ ] Lock mechanism explained with the exact code
- [ ] Idempotency in-flight case addressed
- [ ] Illegal transition guard shown with code
- [ ] AI audit is specific — paste what it gave, what you caught, what you replaced

---

*Good luck. The graders care about the five hard problems. Ship clean money-moving code.*
