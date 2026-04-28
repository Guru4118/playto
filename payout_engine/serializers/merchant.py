from rest_framework import serializers

from payout_engine.models import BankAccount, LedgerEntry, Merchant


class MerchantSerializer(serializers.ModelSerializer):
    class Meta:
        model = Merchant
        fields = ['id', 'name', 'email', 'created_at']


class BankAccountSerializer(serializers.ModelSerializer):
    class Meta:
        model = BankAccount
        fields = [
            'id',
            'account_number',
            'ifsc_code',
            'account_holder_name',
            'is_active',
        ]


class LedgerEntrySerializer(serializers.ModelSerializer):
    class Meta:
        model = LedgerEntry
        fields = [
            'id',
            'amount',
            'entry_type',
            'description',
            'created_at',
            'payout',
        ]
