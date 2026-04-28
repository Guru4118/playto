from rest_framework.response import Response
from rest_framework.views import APIView

from payout_engine.models import LedgerEntry
from payout_engine.serializers.merchant import LedgerEntrySerializer


class LedgerListView(APIView):
    def get(self, request):
        entries = LedgerEntry.objects.filter(merchant=request.user.merchant).order_by(
            '-created_at'
        )[:100]
        return Response(LedgerEntrySerializer(entries, many=True).data)
