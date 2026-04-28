from django.db import models


class IdempotencyKey(models.Model):
    merchant = models.ForeignKey('Merchant', on_delete=models.CASCADE)
    key = models.UUIDField()
    response_body = models.JSONField()
    status_code = models.IntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [('merchant', 'key')]
