"""``GET data/v1/getSUV/{typeCode}/{freqCode}/{clCode}``: standard unit values and their range.

Reference: ``docs/upstream/apidocs/comtrade.json``, operation ``getSUV``; parameters in the
order and spelling the spec lists them. No article of the Help Center's snapshot names the
operation. One row per product code, trade flow, period and quantity unit, and no reporter:
what upstream answered the free key stands in ``docs/upstream/OBSERVED.md`` under "The unit
values".
"""

from xippios.core import Answer

from xippios.comtrade._client import client
from xippios.comtrade.api._query import upstream_query
from xippios.comtrade.models import SuvResponse

__all__ = ["ENDPOINT", "UPSTREAM_NAMES", "get_suv"]

ENDPOINT = "data/v1/getSUV"
"""The operation as its path in the spec has it, under ``/data/v1``."""

UPSTREAM_NAMES: dict[str, str] = {
    "period": "period",
    "cmd_code": "cmdCode",
    "flow_code": "flowCode",
    "qty_unit_code": "qtyUnitCode",
}
"""Query parameters: the wrapper's argument to upstream's spelling, in the spec's order."""


async def get_suv(
    type_code: str,
    freq_code: str,
    cl_code: str,
    *,
    period: str | None = None,
    cmd_code: str | None = None,
    flow_code: str | None = None,
    qty_unit_code: str | None = None,
) -> Answer[SuvResponse]:
    """Call ``data/v1/getSUV`` with the parameters as upstream names them.

    Args:
        type_code: ``typeCode``, ``"C"`` goods or ``"S"`` services.
        freq_code: ``freqCode``, ``"A"`` annual or ``"M"`` monthly.
        cl_code: ``clCode``, the classification, e.g. ``"HS"``.
        period: ``period``, comma-separated years, "Year should be 4 digit year".
        cmd_code: ``cmdCode``, comma-separated product codes, e.g. ``"010121,090111"``.
        flow_code: ``flowCode``, ``"M"`` and ``"X"``, comma-separated, "Omit to not filter."
        qty_unit_code: ``qtyUnitCode``, a quantity unit, e.g. ``"8"`` kilograms.
    """
    return await client.get_answer(
        f"/{ENDPOINT}/{type_code}/{freq_code}/{cl_code}",
        params=upstream_query(
            UPSTREAM_NAMES,
            period=period,
            cmd_code=cmd_code,
            flow_code=flow_code,
            qty_unit_code=qty_unit_code,
        ),
        parse=SuvResponse,
        endpoint=ENDPOINT,
    )
