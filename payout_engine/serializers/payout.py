from rest_framework import serializers

from payout_engine.models import Payout


_PAYOUT_READ_FIELDS = [
    'id',
    'merchant',
    'bank_account',
    'amount_paise',
    'status',
    'idempotency_key',
    'attempts',
    'created_at',
    'updated_at',
    'completed_at',
    'failure_reason',
]


class PayoutSerializer(serializers.ModelSerializer):
    class Meta:
        model = Payout
        fields = _PAYOUT_READ_FIELDS
        read_only_fields = _PAYOUT_READ_FIELDS
