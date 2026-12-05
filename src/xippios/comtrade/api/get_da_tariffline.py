"""``GET data/v1/getDaTariffline/{typeCode}/{freqCode}/{clCode}``: tariff-line datasets.

Reference: ``docs/upstream/apidocs/comtrade.json``, operation ``getDaTariffline``
(operationId ``get-getdatariffline``); parameters in the order and spelling the spec lists
them, those of ``data/v1/getDa``, and ``docs/upstream/help/data-availability.md``, which names
it the "data availability for ... tariffline data". One row per dataset: a reporter's tariff
lines for a period. What upstream answered the free key stands in
``docs/upstream/OBSERVED.md`` under "Trade data": "The free key reaches the tariff lines".
``public/v1/getDATariffline`` is its keyless twin, ``api.public.get_da_tariffline``.
"""

from xippios.core import Answer

from xippios.comtrade._client import client
from xippios.comtrade.api._query import upstream_query
from xippios.comtrade.models import DataAvailabilityTarifflineResponse

__all__ = ["ENDPOINT", "UPSTREAM_NAMES", "get_da_tariffline"]

ENDPOINT = "data/v1/getDaTariffline"
"""The operation as upstream names it in ``help/un-comtrade-api.md``."""

UPSTREAM_NAMES: dict[str, str] = {
    "reporter_code": "reporterCode",
    "period": "period",
    "published_date_from": "publishedDateFrom",
    "published_date_to": "publishedDateTo",
}
"""Query parameters: the wrapper's argument to upstream's spelling, in the spec's order."""


async def get_da_tariffline(
    type_code: str,
    freq_code: str,
    cl_code: str,
    *,
    reporter_code: str | None = None,
    period: str | None = None,
    published_date_from: str | None = None,
    published_date_to: str | None = None,
) -> Answer[DataAvailabilityTarifflineResponse]:
    """Call ``data/v1/getDaTariffline`` with the parameters as upstream names them.

    Args:
        type_code: ``typeCode``, ``"C"`` goods or ``"S"`` services.
        freq_code: ``freqCode``, ``"A"`` annual or ``"M"`` monthly.
        cl_code: ``clCode``, the classification, e.g. ``"HS"``.
        reporter_code: ``reporterCode``, comma-separated reporter codes, e.g. ``"757"``.
        period: ``period``, comma-separated ``YYYY`` or ``YYYYMM`` values.
        published_date_from: ``publishedDateFrom``, ``YYYY-MM-DD``.
        published_date_to: ``publishedDateTo``, ``YYYY-MM-DD``.
    """
    return await client.get_answer(
        f"/{ENDPOINT}/{type_code}/{freq_code}/{cl_code}",
        params=upstream_query(
            UPSTREAM_NAMES,
            reporter_code=reporter_code,
            period=period,
            published_date_from=published_date_from,
            published_date_to=published_date_to,
        ),
        parse=DataAvailabilityTarifflineResponse,
        endpoint=ENDPOINT,
    )
