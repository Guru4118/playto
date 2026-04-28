import json
from datetime import timedelta
from uuid import uuid4

import pytest
from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.utils import timezone
from rest_framework.authtoken.models import Token

from payout_engine.models import BankAccount, IdempotencyKey, LedgerEntry, Merchant, Payout


@pytest.mark.django_db(transaction=True)
class TestIdempotency(TestCase):
    def setUp(self):
        self.merchant = Merchant.objects.create(name='Idem Test', email='idem@test.com')
        self.user = User.objects.create_user(
            username='idem@test.com',
            email='idem@test.com',
            password='pass',
        )
        self.merchant.user = self.user
        self.merchant.save(update_fields=['user'])
        self.token = Token.objects.create(user=self.user).key
        self.bank = BankAccount.objects.create(
            merchant=self.merchant,
            account_number='8888888888',
            ifsc_code='TEST0001234',
            account_holder_name='Idem Test',
        )
        LedgerEntry.objects.create(
            merchant=self.merchant,
            amount=100000,
            entry_type='credit',
        )

    def _post(self, key, amount=5000):
        client = Client()
        payload = json.dumps({'amount_paise': amount, 'bank_account_id': self.bank.id})
        return client.post(
            '/api/v1/payouts/',
            data=payload,
            content_type='application/json',
            HTTP_IDEMPOTENCY_KEY=key,
            HTTP_AUTHORIZATION=f'Token {self.token}',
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
        key = str(uuid4())
        r1 = self._post(key, amount=2000)
        assert r1.status_code == 201

        IdempotencyKey.objects.filter(merchant=self.merchant, key=key).update(
            created_at=timezone.now() - timedelta(hours=25)
        )

        r2 = self._post(key, amount=2000)
        assert r2.status_code == 201
        assert Payout.objects.count() == 2
