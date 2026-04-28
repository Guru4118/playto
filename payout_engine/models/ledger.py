from django.db import models


class LedgerEntry(models.Model):
    ENTRY_TYPES = [
        ('credit', 'Credit'),
        ('debit', 'Debit'),
        ('reversal', 'Reversal'),
    ]

    merchant = models.ForeignKey(
        'Merchant',
        on_delete=models.PROTECT,
        related_name='ledger_entries',
    )
    amount = models.BigIntegerField()
    entry_type = models.CharField(max_length=10, choices=ENTRY_TYPES)
    payout = models.ForeignKey(
        'Payout',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
    )
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['merchant', 'created_at']),
        ]
