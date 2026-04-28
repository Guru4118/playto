import pytest
from django.contrib.auth.models import User
from rest_framework.authtoken.models import Token

from payout_engine.models import BankAccount, LedgerEntry, Merchant


@pytest.fixture
def merchant_with_balance():
    def _make(balance_paise=10000):
        merchant = Merchant.objects.create(
            name='Test',
            email=f'test_{balance_paise}@test.com',
        )
        user = User.objects.create_user(
            username=merchant.email,
            email=merchant.email,
            password='pass',
        )
        merchant.user = user
        merchant.save(update_fields=['user'])
        token = Token.objects.create(user=user)
        bank = BankAccount.objects.create(
            merchant=merchant,
            account_number='1234567890',
            ifsc_code='TEST0001234',
            account_holder_name='Test',
        )
        LedgerEntry.objects.create(
            merchant=merchant,
            amount=balance_paise,
            entry_type='credit',
        )
        return merchant, bank, token.key

    return _make
