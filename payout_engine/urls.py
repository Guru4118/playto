from django.urls import path

from payout_engine.views.ledger import LedgerListView
from payout_engine.views.merchants import (
    BankAccountListView,
    MerchantBalanceView,
    MerchantMeView,
)
from payout_engine.views.payouts import (
    PayoutCreateView,
    PayoutDetailView,
    PayoutListView,
)

urlpatterns = [
    path('merchants/me/', MerchantMeView.as_view()),
    path('merchants/me/balance/', MerchantBalanceView.as_view()),
    path('merchants/me/bank-accounts/', BankAccountListView.as_view()),
    path('payouts/', PayoutCreateView.as_view()),
    path('payouts/list/', PayoutListView.as_view()),
    path('payouts/<int:pk>/', PayoutDetailView.as_view()),
    path('ledger/', LedgerListView.as_view()),
]
