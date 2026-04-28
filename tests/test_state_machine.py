import pytest
from django.test import TestCase

from payout_engine.exceptions import IllegalTransitionError
from payout_engine.models import BankAccount, LedgerEntry, Merchant, Payout
from payout_engine.state_machine import transition_payout
from payout_engine.utils.balance import get_ledger_balance


@pytest.mark.django_db(transaction=True)
class TestStateMachine(TestCase):
    def setUp(self):
        self.merchant = Merchant.objects.create(name='SM Test', email='sm@test.com')
        self.bank = BankAccount.objects.create(
            merchant=self.merchant,
            account_number='7777777777',
            ifsc_code='TEST0001234',
            account_holder_name='SM Test',
        )
        LedgerEntry.objects.create(
            merchant=self.merchant,
            amount=100000,
            entry_type='credit',
        )

    def _payout(self, status='pending'):
        return Payout.objects.create(
            merchant=self.merchant,
            bank_account=self.bank,
            amount_paise=1000,
            status=status,
        )

    def test_legal_pending_to_processing(self):
        p = self._payout('pending')
        transition_payout(p.id, 'processing')
        p.refresh_from_db()
        assert p.status == 'processing'

    def test_legal_processing_to_completed(self):
        p = self._payout('processing')
        before = get_ledger_balance(self.merchant.id)
        transition_payout(p.id, 'completed')
        p.refresh_from_db()
        assert p.status == 'completed'
        assert p.completed_at is not None
        assert get_ledger_balance(self.merchant.id) == before - p.amount_paise

    def test_failed_returns_funds_atomically(self):
        before = get_ledger_balance(self.merchant.id)
        p = self._payout('processing')
        transition_payout(p.id, 'failed')
        after = get_ledger_balance(self.merchant.id)
        assert after == before + p.amount_paise

    def test_completed_is_terminal(self):
        p = self._payout('completed')
        for target in ('pending', 'processing', 'failed'):
            with pytest.raises(IllegalTransitionError):
                transition_payout(p.id, target)

    def test_failed_is_terminal(self):
        p = self._payout('failed')
        for target in ('completed', 'pending'):
            with pytest.raises(IllegalTransitionError):
                transition_payout(p.id, target)
