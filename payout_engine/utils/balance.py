from django.db.models import Sum


def get_ledger_balance(merchant_id: int) -> int:
    from payout_engine.models import LedgerEntry

    result = LedgerEntry.objects.filter(merchant_id=merchant_id).aggregate(
        balance=Sum('amount')
    )
    return result['balance'] or 0


def get_held_balance(merchant_id: int) -> int:
    from payout_engine.models import Payout

    result = Payout.objects.filter(
        merchant_id=merchant_id,
        status__in=['pending', 'processing'],
    ).aggregate(held=Sum('amount_paise'))
    return result['held'] or 0


def get_available_balance(merchant_id: int) -> int:
    return get_ledger_balance(merchant_id) - get_held_balance(merchant_id)
