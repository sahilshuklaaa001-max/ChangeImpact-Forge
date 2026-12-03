import decimal
from . import invoice


def charge(amount: int) -> bool:
    return amount > 0
