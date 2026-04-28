class InsufficientFundsError(Exception):
    """Raised when a payout request exceeds available balance."""

    pass


class IllegalTransitionError(Exception):
    """Raised when a payout state transition violates the state machine."""

    pass
