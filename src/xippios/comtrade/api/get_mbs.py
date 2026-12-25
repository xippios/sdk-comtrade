"""``GET data/v1/getMBS``: the time series of the Monthly Bulletin of Statistics (MBS).

Reference: ``docs/upstream/apidocs/comtrade.json``, path ``/getMBS``, whose operationId is an
opaque hex id, so the wrapper is named from the path (conventions §2). "The MBS data API gives
users access to historical time series of MBS trade tables, notably Tables 38 and 35":
``T35`` "Total trade - value", ``T38`` "Conversion factors", each "(1946-)". No article of the
Help Center's snapshot names the operation. It has no path parameter, and its query parameters
are its own, already in snake case. ``public/v1/getMBS`` is its keyless twin
(``api/public.py``); what upstream answered on both stands in ``docs/upstream/OBSERVED.md``
under "The MBS series".
"""

from xippios.core import Answer

from xippios.comtrade._client import client
from xippios.comtrade.api._query import upstream_query
from xippios.comtrade.models import MbsResponse

__all__ = ["ENDPOINT", "UPSTREAM_NAMES", "get_mbs"]

ENDPOINT = "data/v1/getMBS"
"""The operation as its path in the spec has it, under ``/data/v1``."""

UPSTREAM_NAMES: dict[str, str] = {
    "series_type": "series_type",
    "year": "year",
    "country_code": "country_code",
    "period": "period",
    "period_type": "period_type",
    "table_type": "table_type",
}
"""Query parameters: the wrapper's argument to upstream's spelling, which is the same here, in
the spec's order. The spec's ``format``, ``json`` by default, is not sent
(https://github.com/xippios/sdk-comtrade/issues/45)."""


async def get_mbs(
    *,
    series_type: str | None = None,
    year: str | None = None,
    country_code: str | None = None,
    period: str | None = None,
    period_type: str | None = None,
    table_type: str | None = None,
) -> Answer[MbsResponse]:
    """Call ``data/v1/getMBS`` with the parameters as upstream names them.

    Args:
        series_type: ``series_type``, e.g. ``"T35.A.V.$"``. The spec requires it, and upstream
            answered a call without it with HTTP 404, core's ``NotFoundError``.
        year: ``year``, comma-separated years, "default = any".
        country_code: ``country_code``, comma-separated country codes, e.g. ``"842,392"``.
        period: ``period``, comma-separated ``YYYY`` or ``YYYYMM`` values.
        period_type: ``period_type``, ``"A"``, ``"Q"`` or ``"M"``.
        table_type: ``table_type``, ``"T35"`` or ``"T38"``, "default = any".
    """
    return await client.get_answer(
        f"/{ENDPOINT}",
        params=upstream_query(
            UPSTREAM_NAMES,
            series_type=series_type,
            year=year,
            country_code=country_code,
            period=period,
            period_type=period_type,
            table_type=table_type,
        ),
        parse=MbsResponse,
        endpoint=ENDPOINT,
    )
