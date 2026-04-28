from rest_framework.response import Response
from rest_framework.views import APIView

from payout_engine.models import BankAccount
from payout_engine.serializers.merchant import (
    BankAccountSerializer,
    MerchantSerializer,
)
from payout_engine.utils.balance import (
    get_available_balance,
    get_held_balance,
    get_ledger_balance,
)


class MerchantMeView(APIView):
    def get(self, request):
        merchant = request.user.merchant
        data = MerchantSerializer(merchant).data
        data['ledger_balance'] = get_ledger_balance(merchant.id)
        data['held_balance'] = get_held_balance(merchant.id)
        data['available_balance'] = get_available_balance(merchant.id)
        return Response(data)


class MerchantBalanceView(APIView):
    def get(self, request):
        merchant = request.user.merchant
        ledger = get_ledger_balance(merchant.id)
        held = get_held_balance(merchant.id)
        return Response(
            {
                'ledger_balance': ledger,
                'held_balance': held,
                'available_balance': ledger - held,
            }
        )


class BankAccountListView(APIView):
    def get(self, request):
        accounts = BankAccount.objects.filter(
            merchant=request.user.merchant,
            is_active=True,
        )
        return Response(BankAccountSerializer(accounts, many=True).data)
