from shop import cart
from . import payment, invoice


async def checkout(order_id: str) -> bool:
    return True
