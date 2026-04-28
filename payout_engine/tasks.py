import logging
import random
import time
from datetime import timedelta

from celery import shared_task
from django.db import transaction
from django.utils import timezone

from payout_engine.exceptions import IllegalTransitionError
from payout_engine.state_machine import transition_payout

logger = logging.getLogger(__name__)


@shared_task(bind=True, max_retries=0)
def process_payout(self, payout_id: int):
    logger.info('[process_payout] Starting payout %s', payout_id)

    try:
        transition_payout(payout_id, 'processing')
    except IllegalTransitionError as e:
        logger.warning(
            '[process_payout] Cannot transition payout %s to processing: %s',
            payout_id,
            e,
        )
        return

    outcome = random.choices(
        population=['success', 'failure', 'hang'],
        weights=[70, 20, 10],
        k=1,
    )[0]

    logger.info('[process_payout] Payout %s outcome: %s', payout_id, outcome)

    if outcome == 'hang':
        logger.warning(
            '[process_payout] Payout %s hanging — retry monitor will pick up',
            payout_id,
        )
        return

    time.sleep(random.uniform(0.3, 1.5))

    if outcome == 'success':
        transition_payout(payout_id, 'completed')
    else:
        transition_payout(payout_id, 'failed')


@shared_task
def check_stuck_payouts():
    from payout_engine.models import Payout

    threshold = timezone.now() - timedelta(seconds=30)

    stuck = list(
        Payout.objects.filter(
            status='processing',
            last_attempted_at__lt=threshold,
        ).values_list('id', 'attempts')
    )

    for payout_id, attempts in stuck:
        if attempts >= 3:
            logger.warning(
                '[check_stuck] Payout %s exceeded max retries — failing',
                payout_id,
            )
            try:
                transition_payout(payout_id, 'failed')
            except IllegalTransitionError:
                pass
        else:
            backoff_seconds = 5 * (2**attempts)
            with transaction.atomic():
                updated = Payout.objects.select_for_update(skip_locked=True).filter(
                    id=payout_id,
                    status='processing',
                ).update(
                    attempts=attempts + 1,
                    last_attempted_at=timezone.now(),
                )
                if updated:
                    logger.info(
                        '[check_stuck] Retrying payout %s in %ss',
                        payout_id,
                        backoff_seconds,
                    )
                    process_payout.apply_async(
                        args=[payout_id],
                        countdown=backoff_seconds,
                    )
