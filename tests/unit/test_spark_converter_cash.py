from decimal import Decimal

from settle.revenue.cash_flow.classify import converter_subscription
from settle.revenue.spark_rlusd_conversion import proof


def test_only_verified_converter_subscriptions():
    total = 0
    count = 0
    for p in proof()[0]:
        sent = p["sent"]
        args = (
            "ethereum",
            "0x1601843c5e9bc251a3272907010afa41fa18347e",
            p["pool"],
            sent["token"],
            p["tx_hash"],
            sent["log_index"],
        )
        value = Decimal(sent["amount_usd"])
        if converter_subscription(*args, value):
            assert not converter_subscription(*args, value + 1)
            assert not converter_subscription("base", *args[1:], value)
            count += 1
            total += value
    assert (count, total) == (11, -5200000)
