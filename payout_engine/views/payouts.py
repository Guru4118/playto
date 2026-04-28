import uuid

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from payout_engine.exceptions import InsufficientFundsError
from payout_engine.models import BankAccount, IdempotencyKey, Merchant, Payout
from payout_engine.serializers.payout import PayoutSerializer
from payout_engine.tasks import process_payout
from payout_engine.utils.balance import get_held_balance, get_ledger_balance


class PayoutCreateView(APIView):
    def post(self, request):
        raw_key = request.headers.get('Idempotency-Key')
        if not raw_key:
            return Response(
                {'error': 'Idempotency-Key header is required'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            idempotency_key = uuid.UUID(raw_key)
        except ValueError:
            return Response(
                {'error': 'Idempotency-Key must be a valid UUID'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        merchant = request.user.merchant

        expiry = timezone.now() - timezone.timedelta(hours=24)
        # Drop stale idempotency rows so the same UUID can be reused after 24h
        # without hitting unique_together (merchant, key).
        IdempotencyKey.objects.filter(
            merchant=merchant,
            key=idempotency_key,
            created_at__lt=expiry,
        ).delete()

        existing = IdempotencyKey.objects.filter(
            merchant=merchant,
            key=idempotency_key,
            created_at__gte=expiry,
        ).first()
        if existing:
            return Response(existing.response_body, status=existing.status_code)

        amount_paise = request.data.get('amount_paise')
        bank_account_id = request.data.get('bank_account_id')

        if not isinstance(amount_paise, int) or amount_paise <= 0:
            return Response(
                {'error': 'amount_paise must be a positive integer'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if bank_account_id is None or not isinstance(bank_account_id, int):
            return Response(
                {'error': 'bank_account_id must be an integer'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            payout = self._create_payout_atomic(
                merchant, amount_paise, bank_account_id, idempotency_key
            )
        except InsufficientFundsError as e:
            response_body = {'error': str(e)}
            response_status = status.HTTP_422_UNPROCESSABLE_ENTITY
            self._save_idempotency_key(
                merchant, idempotency_key, response_body, response_status
            )
            return Response(response_body, status=response_status)
        except IntegrityError:
            return Response(
                {'error': 'A request with this idempotency key is already in progress'},
                status=status.HTTP_409_CONFLICT,
            )

        process_payout.delay(payout.id)

        response_body = PayoutSerializer(payout).data
        return Response(response_body, status=status.HTTP_201_CREATED)

    def _create_payout_atomic(self, merchant, amount_paise, bank_account_id, idempotency_key):
        with transaction.atomic():
            merchant_locked = Merchant.objects.select_for_update().get(id=merchant.id)

            ledger_balance = get_ledger_balance(merchant_locked.id)
            held = get_held_balance(merchant_locked.id)
            available = ledger_balance - held

            if available < amount_paise:
                raise InsufficientFundsError(
                    f'Insufficient funds. Available: {available} paise, requested: {amount_paise} paise'
                )

            try:
                bank_account = BankAccount.objects.get(
                    id=bank_account_id,
                    merchant=merchant_locked,
                    is_active=True,
                )
            except BankAccount.DoesNotExist:
                raise InsufficientFundsError('Invalid or inactive bank account')

            payout = Payout.objects.create(
                merchant=merchant_locked,
                amount_paise=amount_paise,
                bank_account=bank_account,
                status='pending',
                idempotency_key=idempotency_key,
                last_attempted_at=timezone.now(),
            )

            IdempotencyKey.objects.create(
                merchant=merchant_locked,
                key=idempotency_key,
                response_body=PayoutSerializer(payout).data,
                status_code=status.HTTP_201_CREATED,
            )

            return payout

    def _save_idempotency_key(self, merchant, key, response_body, status_code):
        try:
            IdempotencyKey.objects.create(
                merchant=merchant,
                key=key,
                response_body=response_body,
                status_code=status_code,
            )
        except IntegrityError:
            pass


class PayoutListView(APIView):
    def get(self, request):
        payouts = Payout.objects.filter(merchant=request.user.merchant).order_by(
            '-created_at'
        )[:50]
        return Response(PayoutSerializer(payouts, many=True).data)


class PayoutDetailView(APIView):
    def get(self, request, pk):
        try:
            payout = Payout.objects.get(id=pk, merchant=request.user.merchant)
        except Payout.DoesNotExist:
            return Response({'error': 'Not found'}, status=status.HTTP_404_NOT_FOUND)
        return Response(PayoutSerializer(payout).data)
