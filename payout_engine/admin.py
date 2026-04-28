from django.contrib import admin

from payout_engine.models import (
    BankAccount,
    IdempotencyKey,
    LedgerEntry,
    Merchant,
    Payout,
)


@admin.register(Merchant)
class MerchantAdmin(admin.ModelAdmin):
    list_display = ['id', 'name', 'email', 'created_at']


@admin.register(Payout)
class PayoutAdmin(admin.ModelAdmin):
    list_display = [
        'id',
        'merchant',
        'amount_paise',
        'status',
        'attempts',
        'created_at',
    ]
    list_filter = ['status']


@admin.register(LedgerEntry)
class LedgerEntryAdmin(admin.ModelAdmin):
    list_display = ['id', 'merchant', 'amount', 'entry_type', 'created_at']
    list_filter = ['entry_type']


admin.site.register(BankAccount)
admin.site.register(IdempotencyKey)
