# Cursor Prompt — Playto Payout Engine

> Paste this entire prompt into Cursor's composer (Agent mode). Do NOT break it into parts. Let the agent complete one phase fully before starting the next.

---

## WHO YOU ARE

You are a senior backend engineer implementing a production-grade payout engine for a fintech company. You write code that is correct under concurrent load, not just code that works in a single-threaded test. Every architectural decision you make must be defensible in a code review by someone who has shipped payment systems.

---

## WHAT YOU ARE BUILDING

A payout engine where merchants can see their balance, request payouts, and track payout status. The system must handle concurrency, idempotency, and data integrity correctly.

**Stack (non-negotiable):**
- Backend: Django 4.x + Django REST Framework
- Database: PostgreSQL (no SQLite, ever)
- Background jobs: Celery + Redis (real async, no sync faking)
- Frontend: React + Tailwind CSS
- Task scheduling: Celery Beat

---

## PROJECT STRUCTURE

Create this exact structure:

```
playto/                        ← Django project root
├── playto/
│   ├── settings.py
│   ├── urls.py
│   ├── celery.py
│   └── wsgi.py
├── payout_engine/             ← main Django app
│   ├── models/
│   │   ├── __init__.py        ← imports all models
│   │   ├── merchant.py
│   │   ├── ledger.py
│   │   ├── payout.py
│   │   └── idempotency.py
│   ├── serializers/
│   │   ├── payout.py
│   │   └── merchant.py
│   ├── views/
│   │   ├── payouts.py
│   │   ├── merchants.py
│   │   └── ledger.py
│   ├── utils/
│   │   └── balance.py
│   ├── exceptions.py
│   ├── state_machine.py
│   ├── tasks.py
│   ├── urls.py
│   ├── admin.py
│   └── management/
│       └── commands/
│           └── seed_merchants.py
├── tests/
│   ├── conftest.py
│   ├── test_concurrency.py
│   ├── test_idempotency.py
│   └── test_state_machine.py
├── frontend/                  ← React app (Vite)
│   ├── src/
│   │   ├── components/
│   │   │   ├── BalanceCard.jsx
│   │   │   ├── PayoutForm.jsx
│   │   │   ├── PayoutTable.jsx
│   │   │   └── LedgerTable.jsx
│   │   ├── hooks/
│   │   │   ├── useMerchantBalance.js
│   │   │   └── usePayouts.js
│   │   ├── utils/
│   │   │   ├── formatPaise.js
│   │   │   └── api.js
│   │   └── pages/
│   │       └── Dashboard.jsx
│   ├── package.json
│   └── vite.config.js
├── docker-compose.yml
├── Procfile
├── requirements.txt
├── .env.example
├── README.md
└── EXPLAINER.md
```

---

## IMPLEMENTATION RULES — READ EVERY LINE, NEVER VIOLATE THESE

### Money rules
- ALL monetary amounts stored as `BigIntegerField` in **paise** (1 rupee = 100 paise). No `FloatField`. No `DecimalField`. This is a hard constraint.
- Balance is NEVER stored as a column on `Merchant`. It is ALWAYS derived at query time using `SUM(amount)` from `LedgerEntry`. No exceptions.
- `LedgerEntry.amount` uses a **signed single column**: positive = money in (credits, reversals), negative = money out (debits). This makes balance = `SUM(amount)` with no conditional logic.
- Available balance = ledger balance − held balance. Held balance = `SUM(amount_paise)` from `Payout` where `status IN ('pending', 'processing')`.

### Concurrency rules
- Every payout creation MUST acquire a row-level lock on the `Merchant` row using `Merchant.objects.select_for_update().get(id=...)` INSIDE a `transaction.atomic()` block.
- The balance check and the payout creation MUST happen inside the SAME `transaction.atomic()` block while the lock is held.
- `select_for_update()` must also be used in `transition_payout()` to lock the `Payout` row before any status change.
- NEVER use Python-level locks (`threading.Lock`, Redis locks as sole mechanism) as a substitute for `SELECT FOR UPDATE`.

### Task enqueueing rule — CRITICAL
- `process_payout.delay(payout.id)` MUST be called AFTER the `transaction.atomic()` block exits (i.e., after the transaction commits), never inside it. If you call `.delay()` inside `atomic()`, the Celery worker may start before the commit lands and query a payout row that does not exist yet.
- Pattern: call `_create_payout_atomic(...)` which returns the payout, then call `process_payout.delay(payout.id)` in the calling method after the helper returns.

### Idempotency rules
- Every `POST /api/v1/payouts/` requires an `Idempotency-Key` header (UUID). Return HTTP 400 if missing or malformed.
- Keys are scoped per merchant: `(merchant_id, key)` is the unique pair.
- Keys expire after 24 hours. After expiry, the same key may be reused and creates a fresh payout.
- The `IdempotencyKey` record is saved INSIDE the same `transaction.atomic()` block as the payout creation. This ensures the record only exists if the payout exists.
- If two concurrent requests arrive with the same key and the first has not committed yet, the second will hit a `unique_together` `IntegrityError`. Catch it and return HTTP 409.
- Save the idempotency record for rejected requests (insufficient funds) too, so retries get the same rejection.

### State machine rules
- Legal transitions ONLY: `pending → processing → completed` OR `pending → processing → failed`.
- `completed` and `failed` are terminal. No transitions out of them, ever.
- ALL status changes ANYWHERE in the codebase go through `transition_payout()` in `state_machine.py`. There is zero direct `payout.status = x; payout.save()` anywhere.
- On `failed` transition: create a positive `LedgerEntry` (reversal) INSIDE the same `transaction.atomic()` block as the status change. If one rolls back, both roll back.

### check_stuck_payouts rules — CRITICAL
- NEVER call `transition_payout()` (which opens its own `transaction.atomic()` + `select_for_update`) inside an outer `transaction.atomic()` loop that already holds `select_for_update` locks on those same rows. This creates nested lock conflicts.
- Correct pattern: first collect stuck payout IDs using `values_list('id', 'attempts')` outside any lock, then handle each payout independently with its own transaction.

### Exception rules
- Define `InsufficientFundsError` and `IllegalTransitionError` ONLY in `payout_engine/exceptions.py`. Import from there everywhere. Never redefine them in view files or task files.

### Test rules
- Use `@pytest.mark.django_db(transaction=True)` for any test involving `select_for_update` — without this, Django wraps tests in a transaction that makes `select_for_update` silently behave differently.
- Create a fresh `Client()` per thread in concurrency tests. Django's test `Client` is not thread-safe across threads.

---

## PHASE 1 — MODELS AND FOUNDATIONS

### Step 1.1 — Django project setup

```bash
django-admin startproject playto .
python manage.py startapp payout_engine
```

`settings.py` must include:
```python
INSTALLED_APPS = [
    ...
    'rest_framework',
    'payout_engine',
]

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': env('DB_NAME', default='playto'),
        'USER': env('DB_USER', default='playto'),
        'PASSWORD': env('DB_PASSWORD', default='playto'),
        'HOST': env('DB_HOST', default='localhost'),
        'PORT': env('DB_PORT', default='5432'),
    }
}

CELERY_BROKER_URL = env('REDIS_URL', default='redis://localhost:6379/0')
CELERY_RESULT_BACKEND = env('REDIS_URL', default='redis://localhost:6379/0')
CELERY_ACCEPT_CONTENT = ['json']
CELERY_TASK_SERIALIZER = 'json'
CELERY_RESULT_SERIALIZER = 'json'
CELERY_TIMEZONE = 'UTC'

CELERY_BEAT_SCHEDULE = {
    'check-stuck-payouts': {
        'task': 'payout_engine.tasks.check_stuck_payouts',
        'schedule': 15.0,
    },
}
```

### Step 1.2 — `playto/celery.py`

```python
import os
from celery import Celery

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'playto.settings')
app = Celery('playto')
app.config_from_object('django.conf:settings', namespace='CELERY')
app.autodiscover_tasks()
```

### Step 1.3 — Models

#### `payout_engine/models/merchant.py`
```python
from django.db import models

class Merchant(models.Model):
    name = models.CharField(max_length=255)
    email = models.EmailField(unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


class BankAccount(models.Model):
    merchant = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name='bank_accounts')
    account_number = models.CharField(max_length=20)
    ifsc_code = models.CharField(max_length=11)
    account_holder_name = models.CharField(max_length=255)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
```

#### `payout_engine/models/ledger.py`
```python
from django.db import models

class LedgerEntry(models.Model):
    ENTRY_TYPES = [
        ('credit', 'Credit'),
        ('debit', 'Debit'),
        ('reversal', 'Reversal'),
    ]
    merchant = models.ForeignKey('Merchant', on_delete=models.PROTECT, related_name='ledger_entries')
    amount = models.BigIntegerField()   # positive = money in, negative = money out. NEVER FloatField.
    entry_type = models.CharField(max_length=10, choices=ENTRY_TYPES)
    payout = models.ForeignKey('Payout', on_delete=models.PROTECT, null=True, blank=True)
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['merchant', 'created_at'])]
```

#### `payout_engine/models/payout.py`
```python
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
    amount_paise = models.BigIntegerField()   # NEVER FloatField, NEVER DecimalField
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

#### `payout_engine/models/idempotency.py`
```python
from django.db import models

class IdempotencyKey(models.Model):
    merchant = models.ForeignKey('Merchant', on_delete=models.CASCADE)
    key = models.UUIDField()
    response_body = models.JSONField()
    status_code = models.IntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [('merchant', 'key')]
        # No explicit indexes — unique_together already creates a unique index in PostgreSQL
```

#### `payout_engine/models/__init__.py`
```python
from .merchant import Merchant, BankAccount
from .ledger import LedgerEntry
from .payout import Payout
from .idempotency import IdempotencyKey

__all__ = ['Merchant', 'BankAccount', 'LedgerEntry', 'Payout', 'IdempotencyKey']
```

### Step 1.4 — `payout_engine/exceptions.py`
```python
class InsufficientFundsError(Exception):
    """Raised when a payout request exceeds available balance."""
    pass

class IllegalTransitionError(Exception):
    """Raised when a payout state transition violates the state machine."""
    pass
```

### Step 1.5 — `payout_engine/utils/balance.py`
```python
from django.db.models import Sum


def get_ledger_balance(merchant_id: int) -> int:
    from payout_engine.models import LedgerEntry
    result = LedgerEntry.objects.filter(
        merchant_id=merchant_id
    ).aggregate(balance=Sum('amount'))
    return result['balance'] or 0


def get_held_balance(merchant_id: int) -> int:
    from payout_engine.models import Payout
    result = Payout.objects.filter(
        merchant_id=merchant_id,
        status__in=['pending', 'processing']
    ).aggregate(held=Sum('amount_paise'))
    return result['held'] or 0


def get_available_balance(merchant_id: int) -> int:
    return get_ledger_balance(merchant_id) - get_held_balance(merchant_id)
```

---

## PHASE 2 — STATE MACHINE

### Step 2.1 — `payout_engine/state_machine.py`

```python
from django.db import transaction
from django.utils import timezone
from payout_engine.exceptions import IllegalTransitionError

LEGAL_TRANSITIONS = {
    'pending':    ['processing'],
    'processing': ['completed', 'failed'],
    'completed':  [],
    'failed':     [],
}


def transition_payout(payout_id: int, new_status: str):
    from payout_engine.models import Payout, LedgerEntry

    with transaction.atomic():
        payout = Payout.objects.select_for_update().get(id=payout_id)

        allowed = LEGAL_TRANSITIONS.get(payout.status, [])
        if new_status not in allowed:
            raise IllegalTransitionError(
                f"Transition '{payout.status}' → '{new_status}' is not permitted. "
                f"Allowed from '{payout.status}': {allowed}"
            )

        payout.status = new_status
        payout.last_attempted_at = timezone.now()

        if new_status == 'failed':
            # Fund return MUST be inside this same atomic block.
            # If this block rolls back, the reversal rolls back too.
            LedgerEntry.objects.create(
                merchant=payout.merchant,
                amount=payout.amount_paise,   # positive = credit back
                entry_type='reversal',
                payout=payout,
                description=f'Reversal for failed payout #{payout.id}'
            )

        if new_status == 'completed':
            payout.completed_at = timezone.now()

        payout.save()

    return payout
```

---

## PHASE 3 — CELERY TASKS

### Step 3.1 — `payout_engine/tasks.py`

```python
import random
import time
import logging
from datetime import timedelta

from celery import shared_task
from django.utils import timezone

from payout_engine.state_machine import transition_payout
from payout_engine.exceptions import IllegalTransitionError

logger = logging.getLogger(__name__)


@shared_task(bind=True, max_retries=0)
def process_payout(self, payout_id: int):
    logger.info(f"[process_payout] Starting payout {payout_id}")

    try:
        transition_payout(payout_id, 'processing')
    except IllegalTransitionError as e:
        logger.warning(f"[process_payout] Cannot transition payout {payout_id} to processing: {e}")
        return

    outcome = random.choices(
        population=['success', 'failure', 'hang'],
        weights=[70, 20, 10],
        k=1
    )[0]

    logger.info(f"[process_payout] Payout {payout_id} outcome: {outcome}")

    if outcome == 'hang':
        logger.warning(f"[process_payout] Payout {payout_id} hanging — retry monitor will pick up")
        return

    time.sleep(random.uniform(0.3, 1.5))

    if outcome == 'success':
        transition_payout(payout_id, 'completed')
    else:
        transition_payout(payout_id, 'failed')


@shared_task
def check_stuck_payouts():
    """
    Runs every 15 seconds via Celery Beat.
    Picks up payouts stuck in 'processing' for > 30 seconds.
    Max 3 retry attempts with exponential backoff (5s, 10s, 20s).
    After 3 attempts, marks as failed and returns funds.

    IMPORTANT: Collects IDs first outside any lock, then handles each independently.
    Do NOT call transition_payout inside an outer atomic loop that holds select_for_update
    on the same rows — that creates nested lock conflicts.
    """
    from payout_engine.models import Payout
    from django.db import transaction

    threshold = timezone.now() - timedelta(seconds=30)

    # Step 1: Collect IDs — no lock held
    stuck = list(Payout.objects.filter(
        status='processing',
        last_attempted_at__lt=threshold
    ).values_list('id', 'attempts'))

    for payout_id, attempts in stuck:
        if attempts >= 3:
            logger.warning(f"[check_stuck] Payout {payout_id} exceeded max retries — failing")
            try:
                transition_payout(payout_id, 'failed')
            except IllegalTransitionError:
                pass  # already transitioned — safe
        else:
            backoff_seconds = 5 * (2 ** attempts)  # 5s, 10s, 20s
            with transaction.atomic():
                updated = Payout.objects.select_for_update(skip_locked=True).filter(
                    id=payout_id,
                    status='processing'
                ).update(
                    attempts=attempts + 1,
                    last_attempted_at=timezone.now()
                )
                if updated:
                    logger.info(f"[check_stuck] Retrying payout {payout_id} in {backoff_seconds}s")
                    process_payout.apply_async(args=[payout_id], countdown=backoff_seconds)
```

---

## PHASE 4 — API VIEWS

### Step 4.1 — `payout_engine/views/payouts.py`

```python
import uuid
from django.db import transaction, IntegrityError
from django.utils import timezone
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status

from payout_engine.models import Merchant, Payout, IdempotencyKey, BankAccount
from payout_engine.utils.balance import get_ledger_balance, get_held_balance
from payout_engine.exceptions import InsufficientFundsError
from payout_engine.serializers.payout import PayoutSerializer
from payout_engine.tasks import process_payout


class PayoutCreateView(APIView):

    def post(self, request):
        # 1. Validate Idempotency-Key header
        raw_key = request.headers.get('Idempotency-Key')
        if not raw_key:
            return Response({'error': 'Idempotency-Key header is required'}, status=400)
        try:
            idempotency_key = uuid.UUID(raw_key)
        except ValueError:
            return Response({'error': 'Idempotency-Key must be a valid UUID'}, status=400)

        merchant = request.user.merchant  # wire up to your auth

        # 2. Return cached response if key seen within 24 hours
        expiry = timezone.now() - timezone.timedelta(hours=24)
        existing = IdempotencyKey.objects.filter(
            merchant=merchant,
            key=idempotency_key,
            created_at__gte=expiry
        ).first()
        if existing:
            return Response(existing.response_body, status=existing.status_code)

        # 3. Validate request body
        amount_paise = request.data.get('amount_paise')
        bank_account_id = request.data.get('bank_account_id')

        if not isinstance(amount_paise, int) or amount_paise <= 0:
            return Response({'error': 'amount_paise must be a positive integer'}, status=400)

        # 4. Create payout atomically
        try:
            payout = self._create_payout_atomic(merchant, amount_paise, bank_account_id, idempotency_key)
        except InsufficientFundsError as e:
            response_body = {'error': str(e)}
            response_status = 422
            self._save_idempotency_key(merchant, idempotency_key, response_body, response_status)
            return Response(response_body, status=response_status)
        except IntegrityError:
            return Response(
                {'error': 'A request with this idempotency key is already in progress'},
                status=409
            )

        # 5. Enqueue AFTER transaction commits — never inside atomic()
        process_payout.delay(payout.id)

        response_body = PayoutSerializer(payout).data
        return Response(response_body, status=201)

    def _create_payout_atomic(self, merchant, amount_paise, bank_account_id, idempotency_key):
        with transaction.atomic():
            # Lock merchant row — blocks concurrent requests for the same merchant
            merchant_locked = Merchant.objects.select_for_update().get(id=merchant.id)

            # Compute balance inside the lock — DB aggregates only
            ledger_balance = get_ledger_balance(merchant_locked.id)
            held = get_held_balance(merchant_locked.id)
            available = ledger_balance - held

            if available < amount_paise:
                raise InsufficientFundsError(
                    f"Insufficient funds. Available: {available} paise, requested: {amount_paise} paise"
                )

            # Validate bank account belongs to this merchant
            try:
                bank_account = BankAccount.objects.get(
                    id=bank_account_id,
                    merchant=merchant_locked,
                    is_active=True
                )
            except BankAccount.DoesNotExist:
                raise InsufficientFundsError("Invalid or inactive bank account")

            payout = Payout.objects.create(
                merchant=merchant_locked,
                amount_paise=amount_paise,
                bank_account=bank_account,
                status='pending',
                idempotency_key=idempotency_key,
                last_attempted_at=timezone.now()
            )

            # Save idempotency record in same transaction
            IdempotencyKey.objects.create(
                merchant=merchant_locked,
                key=idempotency_key,
                response_body=PayoutSerializer(payout).data,
                status_code=201
            )

            return payout
        # Transaction committed — safe to enqueue now (caller handles this)

    def _save_idempotency_key(self, merchant, key, response_body, status_code):
        try:
            IdempotencyKey.objects.create(
                merchant=merchant,
                key=key,
                response_body=response_body,
                status_code=status_code
            )
        except IntegrityError:
            pass


class PayoutListView(APIView):
    def get(self, request):
        payouts = Payout.objects.filter(
            merchant=request.user.merchant
        ).order_by('-created_at')[:50]
        return Response(PayoutSerializer(payouts, many=True).data)


class PayoutDetailView(APIView):
    def get(self, request, pk):
        try:
            payout = Payout.objects.get(id=pk, merchant=request.user.merchant)
        except Payout.DoesNotExist:
            return Response({'error': 'Not found'}, status=404)
        return Response(PayoutSerializer(payout).data)
```

### Step 4.2 — `payout_engine/views/merchants.py`

```python
from rest_framework.views import APIView
from rest_framework.response import Response
from payout_engine.utils.balance import get_ledger_balance, get_held_balance, get_available_balance
from payout_engine.models import BankAccount
from payout_engine.serializers.merchant import MerchantSerializer, BankAccountSerializer


class MerchantMeView(APIView):
    def get(self, request):
        merchant = request.user.merchant
        data = MerchantSerializer(merchant).data
        data['ledger_balance'] = get_ledger_balance(merchant.id)
        data['held_balance'] = get_held_balance(merchant.id)
        data['available_balance'] = get_available_balance(merchant.id)
        return Response(data)


class MerchantBalanceView(APIView):
    def get(self, request):
        merchant = request.user.merchant
        ledger = get_ledger_balance(merchant.id)
        held = get_held_balance(merchant.id)
        return Response({
            'ledger_balance': ledger,
            'held_balance': held,
            'available_balance': ledger - held,
        })


class BankAccountListView(APIView):
    def get(self, request):
        accounts = BankAccount.objects.filter(
            merchant=request.user.merchant, is_active=True
        )
        return Response(BankAccountSerializer(accounts, many=True).data)
```

### Step 4.3 — `payout_engine/views/ledger.py`

```python
from rest_framework.views import APIView
from rest_framework.response import Response
from payout_engine.models import LedgerEntry
from payout_engine.serializers.merchant import LedgerEntrySerializer


class LedgerListView(APIView):
    def get(self, request):
        entries = LedgerEntry.objects.filter(
            merchant=request.user.merchant
        ).order_by('-created_at')[:100]
        return Response(LedgerEntrySerializer(entries, many=True).data)
```

### Step 4.4 — `payout_engine/urls.py`

```python
from django.urls import path
from payout_engine.views.payouts import PayoutCreateView, PayoutListView, PayoutDetailView
from payout_engine.views.merchants import MerchantMeView, MerchantBalanceView, BankAccountListView
from payout_engine.views.ledger import LedgerListView

urlpatterns = [
    path('merchants/me/', MerchantMeView.as_view()),
    path('merchants/me/balance/', MerchantBalanceView.as_view()),
    path('merchants/me/bank-accounts/', BankAccountListView.as_view()),
    path('payouts/', PayoutCreateView.as_view()),
    path('payouts/list/', PayoutListView.as_view()),
    path('payouts/<int:pk>/', PayoutDetailView.as_view()),
    path('ledger/', LedgerListView.as_view()),
]
```

Include in `playto/urls.py`:
```python
path('api/v1/', include('payout_engine.urls')),
```

### Step 4.5 — Serializers

#### `payout_engine/serializers/payout.py`
```python
from rest_framework import serializers
from payout_engine.models import Payout

class PayoutSerializer(serializers.ModelSerializer):
    class Meta:
        model = Payout
        fields = [
            'id', 'merchant', 'bank_account', 'amount_paise',
            'status', 'idempotency_key', 'attempts',
            'created_at', 'updated_at', 'completed_at', 'failure_reason'
        ]
        read_only_fields = fields
```

#### `payout_engine/serializers/merchant.py`
```python
from rest_framework import serializers
from payout_engine.models import Merchant, BankAccount, LedgerEntry

class MerchantSerializer(serializers.ModelSerializer):
    class Meta:
        model = Merchant
        fields = ['id', 'name', 'email', 'created_at']

class BankAccountSerializer(serializers.ModelSerializer):
    class Meta:
        model = BankAccount
        fields = ['id', 'account_number', 'ifsc_code', 'account_holder_name', 'is_active']

class LedgerEntrySerializer(serializers.ModelSerializer):
    class Meta:
        model = LedgerEntry
        fields = ['id', 'amount', 'entry_type', 'description', 'created_at', 'payout']
```

---

## PHASE 5 — AUTHENTICATION (SIMPLE TOKEN AUTH)

Use DRF's `TokenAuthentication`. Create a `User` model extension that links `User → Merchant` via a `OneToOneField`. Wire `request.user.merchant` to work. Add `rest_framework.authtoken` to `INSTALLED_APPS`. Seed tokens for each test merchant.

---

## PHASE 6 — SEED SCRIPT

### `payout_engine/management/commands/seed_merchants.py`

```python
from django.core.management.base import BaseCommand
from django.contrib.auth.models import User
from rest_framework.authtoken.models import Token
from payout_engine.models import Merchant, BankAccount, LedgerEntry


class Command(BaseCommand):
    help = 'Seed 3 merchants with credit history'

    def handle(self, *args, **kwargs):
        data = [
            {'name': 'Acme Digital Agency',   'email': 'acme@example.com',  'credits': [50000, 75000, 30000]},
            {'name': 'Riya Freelance Studio',  'email': 'riya@example.com',  'credits': [120000, 80000]},
            {'name': 'Nexus SaaS Co',          'email': 'nexus@example.com', 'credits': [200000, 150000, 50000]},
        ]

        for d in data:
            merchant, created = Merchant.objects.get_or_create(
                email=d['email'], defaults={'name': d['name']}
            )
            if not created:
                self.stdout.write(f'Skipping {d["name"]} — already exists')
                continue

            user = User.objects.create_user(
                username=d['email'], email=d['email'], password='testpass123'
            )
            # Link user to merchant — requires a UserProfile or OneToOne on Merchant
            merchant.user = user
            merchant.save()
            Token.objects.get_or_create(user=user)

            BankAccount.objects.create(
                merchant=merchant,
                account_number=f'10000{merchant.id:06d}',
                ifsc_code='HDFC0001234',
                account_holder_name=d['name']
            )

            for amount in d['credits']:
                LedgerEntry.objects.create(
                    merchant=merchant,
                    amount=amount,
                    entry_type='credit',
                    description='Simulated customer payment'
                )

            total = sum(d['credits'])
            self.stdout.write(self.style.SUCCESS(
                f'Created: {merchant.name} | Balance: ₹{total/100:.2f} | Token: {Token.objects.get(user=user).key}'
            ))
```

---

## PHASE 7 — TESTS

### `tests/conftest.py`
```python
import pytest
from django.contrib.auth.models import User
from rest_framework.authtoken.models import Token
from payout_engine.models import Merchant, BankAccount, LedgerEntry


@pytest.fixture
def merchant_with_balance():
    def _make(balance_paise=10000):
        merchant = Merchant.objects.create(name='Test', email=f'test_{balance_paise}@test.com')
        user = User.objects.create_user(username=merchant.email, email=merchant.email)
        merchant.user = user
        merchant.save()
        token = Token.objects.create(user=user)
        bank = BankAccount.objects.create(
            merchant=merchant,
            account_number='1234567890',
            ifsc_code='TEST0001234',
            account_holder_name='Test'
        )
        LedgerEntry.objects.create(
            merchant=merchant, amount=balance_paise, entry_type='credit'
        )
        return merchant, bank, token.key
    return _make
```

### `tests/test_concurrency.py`
```python
import threading
import pytest
from uuid import uuid4
from django.test import TestCase, Client
from payout_engine.models import Payout
from payout_engine.utils.balance import get_ledger_balance, get_held_balance


@pytest.mark.django_db(transaction=True)
class TestConcurrentPayouts(TestCase):

    def setUp(self):
        from django.contrib.auth.models import User
        from rest_framework.authtoken.models import Token
        from payout_engine.models import Merchant, BankAccount, LedgerEntry

        self.merchant = Merchant.objects.create(name='Concurrent Test', email='concurrent@test.com')
        self.user = User.objects.create_user(username='concurrent@test.com')
        self.merchant.user = self.user
        self.merchant.save()
        self.token = Token.objects.create(user=self.user).key
        self.bank = BankAccount.objects.create(
            merchant=self.merchant, account_number='9999999999',
            ifsc_code='TEST0001234', account_holder_name='Concurrent Test'
        )
        LedgerEntry.objects.create(merchant=self.merchant, amount=10000, entry_type='credit')

    def test_two_concurrent_60_rupee_requests_only_one_succeeds(self):
        results = []
        lock = threading.Lock()

        def attempt_payout():
            thread_client = Client()  # fresh Client per thread — not thread-safe to share
            response = thread_client.post(
                '/api/v1/payouts/',
                data={'amount_paise': 6000, 'bank_account_id': self.bank.id},
                content_type='application/json',
                HTTP_IDEMPOTENCY_KEY=str(uuid4()),
                HTTP_AUTHORIZATION=f'Token {self.token}'
            )
            with lock:
                results.append(response.status_code)

        threads = [threading.Thread(target=attempt_payout) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert sorted(results) == [201, 422], f"Expected [201, 422], got {sorted(results)}"
        assert Payout.objects.count() == 1
        assert get_ledger_balance(self.merchant.id) - get_held_balance(self.merchant.id) >= 0
```

### `tests/test_idempotency.py`
```python
import pytest
from uuid import uuid4
from django.test import TestCase, Client
from payout_engine.models import Payout


@pytest.mark.django_db(transaction=True)
class TestIdempotency(TestCase):

    def setUp(self):
        from django.contrib.auth.models import User
        from rest_framework.authtoken.models import Token
        from payout_engine.models import Merchant, BankAccount, LedgerEntry

        self.merchant = Merchant.objects.create(name='Idem Test', email='idem@test.com')
        self.user = User.objects.create_user(username='idem@test.com')
        self.merchant.user = self.user
        self.merchant.save()
        self.token = Token.objects.create(user=self.user).key
        self.bank = BankAccount.objects.create(
            merchant=self.merchant, account_number='8888888888',
            ifsc_code='TEST0001234', account_holder_name='Idem Test'
        )
        LedgerEntry.objects.create(merchant=self.merchant, amount=100000, entry_type='credit')

    def _post(self, key, amount=5000):
        c = Client()
        return c.post(
            '/api/v1/payouts/',
            data={'amount_paise': amount, 'bank_account_id': self.bank.id},
            content_type='application/json',
            HTTP_IDEMPOTENCY_KEY=key,
            HTTP_AUTHORIZATION=f'Token {self.token}'
        )

    def test_same_key_returns_identical_response(self):
        key = str(uuid4())
        r1 = self._post(key)
        r2 = self._post(key)
        assert r1.status_code == r2.status_code == 201
        assert r1.json() == r2.json()
        assert Payout.objects.count() == 1

    def test_different_keys_create_separate_payouts(self):
        self._post(str(uuid4()))
        self._post(str(uuid4()))
        assert Payout.objects.count() == 2

    def test_expired_key_allows_new_payout(self):
        from django.utils import timezone
        from datetime import timedelta
        from payout_engine.models import IdempotencyKey

        key = str(uuid4())
        r1 = self._post(key, amount=2000)
        assert r1.status_code == 201

        IdempotencyKey.objects.filter(merchant=self.merchant, key=key).update(
            created_at=timezone.now() - timedelta(hours=25)
        )

        r2 = self._post(key, amount=2000)
        assert r2.status_code == 201
        assert Payout.objects.count() == 2
```

### `tests/test_state_machine.py`
```python
import pytest
from django.test import TestCase
from payout_engine.models import Merchant, BankAccount, LedgerEntry, Payout
from payout_engine.state_machine import transition_payout
from payout_engine.exceptions import IllegalTransitionError
from payout_engine.utils.balance import get_ledger_balance


@pytest.mark.django_db(transaction=True)
class TestStateMachine(TestCase):

    def setUp(self):
        self.merchant = Merchant.objects.create(name='SM Test', email='sm@test.com')
        self.bank = BankAccount.objects.create(
            merchant=self.merchant, account_number='7777777777',
            ifsc_code='TEST0001234', account_holder_name='SM Test'
        )
        LedgerEntry.objects.create(merchant=self.merchant, amount=100000, entry_type='credit')

    def _payout(self, status='pending'):
        return Payout.objects.create(
            merchant=self.merchant, bank_account=self.bank,
            amount_paise=1000, status=status
        )

    def test_legal_pending_to_processing(self):
        p = self._payout('pending')
        transition_payout(p.id, 'processing')
        p.refresh_from_db()
        assert p.status == 'processing'

    def test_legal_processing_to_completed(self):
        p = self._payout('processing')
        transition_payout(p.id, 'completed')
        p.refresh_from_db()
        assert p.status == 'completed'
        assert p.completed_at is not None

    def test_failed_returns_funds_atomically(self):
        before = get_ledger_balance(self.merchant.id)
        p = self._payout('processing')
        transition_payout(p.id, 'failed')
        after = get_ledger_balance(self.merchant.id)
        assert after == before + p.amount_paise

    def test_completed_is_terminal(self):
        p = self._payout('completed')
        with pytest.raises(IllegalTransitionError):
            transition_payout(p.id, 'pending')
        with pytest.raises(IllegalTransitionError):
            transition_payout(p.id, 'processing')
        with pytest.raises(IllegalTransitionError):
            transition_payout(p.id, 'failed')

    def test_failed_is_terminal(self):
        p = self._payout('failed')
        with pytest.raises(IllegalTransitionError):
            transition_payout(p.id, 'completed')
        with pytest.raises(IllegalTransitionError):
            transition_payout(p.id, 'pending')
```

---

## PHASE 8 — REACT FRONTEND

### Step 8.1 — Setup
```bash
cd frontend
npm create vite@latest . -- --template react
npm install axios uuid
npm install -D tailwindcss postcss autoprefixer
npx tailwindcss init -p
```

### Step 8.2 — `src/utils/formatPaise.js`
```js
export function formatPaise(paise) {
  return new Intl.NumberFormat('en-IN', {
    style: 'currency',
    currency: 'INR',
    minimumFractionDigits: 2,
  }).format(paise / 100);
}
```

### Step 8.3 — `src/utils/api.js`
```js
import axios from 'axios';

const api = axios.create({
  baseURL: import.meta.env.VITE_API_URL || 'http://localhost:8000/api/v1',
});

api.interceptors.request.use(config => {
  const token = localStorage.getItem('auth_token');
  if (token) config.headers.Authorization = `Token ${token}`;
  return config;
});

export default api;
```

### Step 8.4 — Hooks

#### `src/hooks/useMerchantBalance.js`
```js
import { useState, useEffect } from 'react';
import api from '../utils/api';

export function useMerchantBalance(intervalMs = 5000) {
  const [balance, setBalance] = useState(null);

  useEffect(() => {
    const fetch = () => api.get('/merchants/me/balance/').then(r => setBalance(r.data));
    fetch();
    const id = setInterval(fetch, intervalMs);
    return () => clearInterval(id);
  }, [intervalMs]);

  return balance;
}
```

#### `src/hooks/usePayouts.js`
```js
import { useState, useEffect } from 'react';
import api from '../utils/api';

export function usePayouts(intervalMs = 5000) {
  const [payouts, setPayouts] = useState([]);

  useEffect(() => {
    const fetch = () => api.get('/payouts/list/').then(r => setPayouts(r.data));
    fetch();
    const id = setInterval(fetch, intervalMs);
    return () => clearInterval(id);
  }, [intervalMs]);

  return payouts;
}
```

### Step 8.5 — Components

#### `src/components/BalanceCard.jsx`
Display `available_balance` prominently. Display `held_balance` below it in a muted style. Show both in rupees using `formatPaise`. Never show raw paise to the user.

#### `src/components/PayoutForm.jsx`
- Input: amount in rupees (user types rupees, multiply by 100 before sending)
- Dropdown: bank account selector (fetch from `/merchants/me/bank-accounts/`)
- On submit:
  - Generate a fresh UUID with `uuidv4()` as the `Idempotency-Key` — per submission, not per page load
  - Set `loading = true` to disable the button
  - POST to `/api/v1/payouts/` with `Idempotency-Key` header
  - Show success or error message
  - Set `loading = false` in finally block
- `amount_paise` sent as integer: `Math.round(parseFloat(amountRupees) * 100)`

#### `src/components/PayoutTable.jsx`
- Columns: ID, Amount (rupees), Status (coloured badge), Bank Account, Created At
- Status badge colours: `pending=yellow`, `processing=blue`, `completed=green`, `failed=red`
- Data from `usePayouts()` hook — auto-refreshes every 5 seconds

#### `src/components/LedgerTable.jsx`
- Columns: Type, Amount (rupees, green if positive, red if negative), Description, Date
- Data from `GET /api/v1/ledger/`

#### `src/pages/Dashboard.jsx`
Assemble all four components. Header with merchant name. `BalanceCard` at top. `PayoutForm` beside it. `PayoutTable` below. `LedgerTable` at the bottom.

---

## PHASE 9 — INFRASTRUCTURE

### `docker-compose.yml`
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
    volumes:
      - postgres_data:/var/lib/postgresql/data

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
    env_file: .env

  worker:
    build: .
    command: celery -A playto worker --loglevel=info --concurrency=2
    volumes:
      - .:/app
    depends_on:
      - db
      - redis
    env_file: .env

  beat:
    build: .
    command: celery -A playto beat --loglevel=info --scheduler django_celery_beat.schedulers:DatabaseScheduler
    volumes:
      - .:/app
    depends_on:
      - db
      - redis
    env_file: .env

volumes:
  postgres_data:
```

### `Procfile` (for Railway/Render)
```
web: gunicorn playto.wsgi --workers 2 --bind 0.0.0.0:$PORT
worker: celery -A playto worker --loglevel=info
beat: celery -A playto beat --loglevel=info
```

### `requirements.txt`
```
django>=4.2
djangorestframework
psycopg2-binary
celery[redis]
django-celery-beat
redis
gunicorn
python-decouple
```

---

## PHASE 10 — ADMIN REGISTRATION

Register all models in `payout_engine/admin.py` so the Django admin is useful for inspecting data during development:

```python
from django.contrib import admin
from payout_engine.models import Merchant, BankAccount, LedgerEntry, Payout, IdempotencyKey

@admin.register(Merchant)
class MerchantAdmin(admin.ModelAdmin):
    list_display = ['id', 'name', 'email', 'created_at']

@admin.register(Payout)
class PayoutAdmin(admin.ModelAdmin):
    list_display = ['id', 'merchant', 'amount_paise', 'status', 'attempts', 'created_at']
    list_filter = ['status']

@admin.register(LedgerEntry)
class LedgerEntryAdmin(admin.ModelAdmin):
    list_display = ['id', 'merchant', 'amount', 'entry_type', 'created_at']
    list_filter = ['entry_type']

admin.site.register(BankAccount)
admin.site.register(IdempotencyKey)
```

---

## THINGS CURSOR MUST NEVER DO

1. **Never** use `FloatField` or `DecimalField` for any monetary amount anywhere.
2. **Never** store a balance column on `Merchant` — always compute from `SUM`.
3. **Never** call `process_payout.delay()` inside a `transaction.atomic()` block.
4. **Never** call `transition_payout()` inside an outer `transaction.atomic()` loop that holds a `select_for_update` lock on the same row.
5. **Never** do balance arithmetic in Python on fetched rows — always use `Sum()` at the DB level.
6. **Never** do a direct `payout.status = x; payout.save()` — all status changes go through `transition_payout()`.
7. **Never** define `InsufficientFundsError` or `IllegalTransitionError` anywhere except `exceptions.py`.
8. **Never** share a single `Client()` across threads in tests.
9. **Never** add a manual `indexes` entry to `IdempotencyKey.Meta` — `unique_together` already creates it.
10. **Never** check the idempotency key outside the `transaction.atomic()` block that creates the payout — the check and the creation are atomically linked.

---

## FINAL SELF-CHECK BEFORE SAYING DONE

After completing all phases, verify:

```bash
# No float or decimal fields for money
grep -r "FloatField\|DecimalField" payout_engine/models/

# select_for_update in both payout creation and state machine
grep -rn "select_for_update" payout_engine/

# process_payout.delay is NOT inside any with transaction.atomic block
grep -n "process_payout.delay" payout_engine/views/payouts.py

# All exceptions imported from exceptions.py
grep -rn "InsufficientFundsError\|IllegalTransitionError" payout_engine/ | grep -v "exceptions.py"

# Run tests
pytest tests/ -v --tb=short

# Seed data
python manage.py seed_merchants
```

All of these checks must pass before the implementation is considered complete.
