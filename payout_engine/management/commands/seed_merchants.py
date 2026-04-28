from django.contrib.auth.models import User
from django.core.management.base import BaseCommand
from rest_framework.authtoken.models import Token

from payout_engine.models import BankAccount, LedgerEntry, Merchant


class Command(BaseCommand):
    help = 'Seed 3 merchants with credit history'

    def handle(self, *args, **kwargs):
        data = [
            {
                'name': 'Acme Digital Agency',
                'email': 'acme@example.com',
                'credits': [50000, 75000, 30000],
            },
            {
                'name': 'Riya Freelance Studio',
                'email': 'riya@example.com',
                'credits': [120000, 80000],
            },
            {
                'name': 'Nexus SaaS Co',
                'email': 'nexus@example.com',
                'credits': [200000, 150000, 50000],
            },
        ]

        for d in data:
            merchant, created = Merchant.objects.get_or_create(
                email=d['email'],
                defaults={'name': d['name']},
            )
            if not created:
                self.stdout.write(self.style.WARNING(f'Skipping {d["name"]} — already exists'))
                continue

            user = User.objects.create_user(
                username=d['email'],
                email=d['email'],
                password='testpass123',
            )
            merchant.user = user
            merchant.save(update_fields=['user'])
            token, _ = Token.objects.get_or_create(user=user)

            BankAccount.objects.create(
                merchant=merchant,
                account_number=f'10000{merchant.id:06d}',
                ifsc_code='HDFC0001234',
                account_holder_name=d['name'],
            )

            for amount in d['credits']:
                LedgerEntry.objects.create(
                    merchant=merchant,
                    amount=amount,
                    entry_type='credit',
                    description='Simulated customer payment',
                )

            total = sum(d['credits'])
            self.stdout.write(
                self.style.SUCCESS(
                    f'Created: {merchant.name} | Balance INR: {total / 100:.2f} | Token: {token.key}'
                )
            )

        self.stdout.write(self.style.SUCCESS('Seeding complete.'))
