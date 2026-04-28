import threading
from uuid import uuid4

import pytest
from django.contrib.auth.models import User
from django.db import close_old_connections, connections
from django.test import TransactionTestCase
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from payout_engine.models import BankAccount, LedgerEntry, Merchant, Payout
from payout_engine.utils.balance import get_held_balance, get_ledger_balance


@pytest.mark.django_db(transaction=True)
class TestConcurrentPayouts(TransactionTestCase):
    def setUp(self):
        self.merchant = Merchant.objects.create(
            name='Concurrent Test',
            email='concurrent@test.com',
        )
        self.user = User.objects.create_user(
            username='concurrent@test.com',
            email='concurrent@test.com',
            password='pass',
        )
        self.merchant.user = self.user
        self.merchant.save(update_fields=['user'])
        self.token = Token.objects.create(user=self.user).key
        self.bank = BankAccount.objects.create(
            merchant=self.merchant,
            account_number='9999999999',
            ifsc_code='TEST0001234',
            account_holder_name='Concurrent Test',
        )
        LedgerEntry.objects.create(
            merchant=self.merchant,
            amount=10000,
            entry_type='credit',
        )

    def test_two_concurrent_60_rupee_requests_only_one_succeeds(self):
        results = []
        lock = threading.Lock()

        token = self.token

        def attempt_payout():
            try:
                thread_client = APIClient()
                thread_client.credentials(HTTP_AUTHORIZATION=f'Token {token}')
                response = thread_client.post(
                    '/api/v1/payouts/',
                    {'amount_paise': 6000, 'bank_account_id': self.bank.id},
                    format='json',
                    HTTP_IDEMPOTENCY_KEY=str(uuid4()),
                )
                with lock:
                    results.append(response.status_code)
            finally:
                close_old_connections()

        threads = [threading.Thread(target=attempt_payout) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        connections.close_all()

        assert sorted(results) == [201, 422], f'Expected [201, 422], got {sorted(results)}'
        assert Payout.objects.count() == 1
        assert get_ledger_balance(self.merchant.id) - get_held_balance(self.merchant.id) >= 0
