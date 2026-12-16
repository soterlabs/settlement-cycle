"""D-255. Grove's 2025 USDe/sUSDe share was outstanding until February 13."""

from decimal import Decimal

from .model import metric

LINE = "partner-share-paid"
PAYMENT = "ethereum:0x3d3bc8343cd0b21fa080fc62c2c877b9fd79c61d8c8a7b281b005c3ce87b1158:228"
PAID = "2026-02-13"
AMOUNT = Decimal("78394")


def matches(event, sender, receiver, signed):
    if f"{event['chain']}:{event['tx_hash']}:{event['log_index']}" != PAYMENT:
        return False
    if (sender != "0x3300f198988e4c9c63f75df86de36421f06af8c4"
            or receiver != "0x1369f7b2b38c76b6478c0f0e66d94923421891ba"
            or event["address"] != "0xdc035d45d973e3ec169d2276ddab16f1e407384f"
            or signed != -AMOUNT):
        raise ValueError("Grove share payment differs from Ethereum receipt")
    return True


def outstanding(cutoff, ref):
    cell = metric(AMOUNT if str(cutoff) < PAID else 0, recognition="closing_balance",
                  refs=["D-255: Grove 2025 revenue share", PAYMENT])
    cell.update(source_refs=[ref], basis="D-255 partner payable")
    return cell
