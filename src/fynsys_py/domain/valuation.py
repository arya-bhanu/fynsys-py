"""Investment lot valuation rules (Requirements 9.6 and 9.8).

Pure functions with no I/O. Reading lots, unit prices, and rates lives in
``fynsys_py.services.valuation``.

For one Investment_Lot on a valuation date:

- market value = units x valuation unit price x valuation rate
- unrealized gain = market value - acquisition cost
- price effect = units x (valuation unit price - purchase unit price) x valuation rate
- currency effect = unrealized gain - price effect

IDR results are quantized to two decimal places with ROUND_HALF_UP. The
currency effect is the remainder, so price effect plus currency effect equals
the unrealized gain exactly.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, localcontext

IDR_QUANTUM = Decimal("0.01")

# The product of units, prices, and rates (six decimals each) is exact at this
# precision, so the only rounding happens in the final quantize step.
_PRODUCT_PRECISION = 50


@dataclass(frozen=True)
class LotValuation:
    """Valuation of one Investment_Lot on one date. All amounts are IDR."""

    lot_id: int
    market_value_idr: Decimal
    acquisition_cost_idr: Decimal
    unrealized_gain_idr: Decimal
    price_effect_idr: Decimal
    currency_effect_idr: Decimal


def value_lot(
    lot_id: int,
    units: Decimal,
    acquisition_cost_idr: Decimal,
    purchase_unit_price: Decimal,
    valuation_unit_price: Decimal,
    valuation_rate: Decimal,
) -> LotValuation:
    """Return the market value, gain, and its price and currency split for one lot.

    Args:
        lot_id: Identifier of the lot, carried through to the result.
        units: Units held. Must be > 0.
        acquisition_cost_idr: IDR cost of the lot.
        purchase_unit_price: Unit price on the purchase date, in the investment currency.
        valuation_unit_price: Unit price on the valuation date. Must be > 0.
        valuation_rate: IDR per unit of the investment currency on the valuation date.
            Must be > 0.

    Raises:
        ValueError: ``units``, ``valuation_unit_price``, or ``valuation_rate`` is not
            positive.
    """
    if units <= 0:
        raise ValueError("Units must be positive.")
    if valuation_unit_price <= 0:
        raise ValueError("Valuation unit price must be positive.")
    if valuation_rate <= 0:
        raise ValueError("Valuation exchange rate must be positive.")

    with localcontext() as ctx:
        ctx.prec = _PRODUCT_PRECISION
        market_value = _to_idr(units * valuation_unit_price * valuation_rate)
        price_effect = _to_idr(
            units * (valuation_unit_price - purchase_unit_price) * valuation_rate
        )

    unrealized_gain = market_value - acquisition_cost_idr
    return LotValuation(
        lot_id=lot_id,
        market_value_idr=market_value,
        acquisition_cost_idr=acquisition_cost_idr,
        unrealized_gain_idr=unrealized_gain,
        price_effect_idr=price_effect,
        currency_effect_idr=unrealized_gain - price_effect,
    )


def _to_idr(value: Decimal) -> Decimal:
    return value.quantize(IDR_QUANTUM, rounding=ROUND_HALF_UP)
