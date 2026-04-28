from django.db import transaction
from django.utils import timezone

from payout_engine.exceptions import IllegalTransitionError

LEGAL_TRANSITIONS = {
    'pending': ['processing'],
    'processing': ['completed', 'failed'],
    'completed': [],
    'failed': [],
}


def transition_payout(payout_id: int, new_status: str):
    from payout_engine.models import LedgerEntry, Payout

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
            LedgerEntry.objects.create(
                merchant=payout.merchant,
                amount=payout.amount_paise,
                entry_type='reversal',
                payout=payout,
                description=f'Reversal for failed payout #{payout.id}',
            )

        if new_status == 'completed':
            payout.completed_at = timezone.now()
            LedgerEntry.objects.create(
                merchant=payout.merchant,
                amount=-payout.amount_paise,
                entry_type='debit',
                payout=payout,
                description=f'Debit for completed payout #{payout.id}',
            )

        payout.save()

    return payout
