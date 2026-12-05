"""``GET data/v1/getTariffline/{typeCode}/{freqCode}/{clCode}``: tariff lines with the key.

Reference: ``docs/upstream/apidocs/comtrade.json``, operation ``getTariffline`` (operationId
``get-gettariffline``); parameters in the order and spelling the spec lists them, the
parameters of ``data/v1/get`` without ``aggregateBy`` and ``breakdownMode``. One query
parameter the spec does not list is sent as the wrapper of ``data/v1/get`` sends it, after
those it lists: ``maxRecords``, which caps the rows there and here
(``docs/upstream/OBSERVED.md``, "``maxRecords`` caps the rows" and "``maxRecords`` caps the
tariff lines"). The spec answers ``getTariffline`` with HTTP 403 "User not
allowed" for a free key not on its allow-list. What upstream answered the free key stands in
``docs/upstream/OBSERVED.md`` under "Trade data": "The free key reaches the tariff lines".

The answer is the envelope of ``public/v1/previewTariffline``, ``TradeDataTarifflineResponse``.
Error shapes are mapped once in ``xippios.comtrade._client.classify``.
"""

from xippios.core import Answer

from xippios.comtrade._client import client
from xippios.comtrade.api._query import upstream_query
from xippios.comtrade.models import TradeDataTarifflineResponse

__all__ = ["ENDPOINT", "UPSTREAM_NAMES", "get_tariffline"]

ENDPOINT = "data/v1/getTariffline"
"""The operation as upstream names it in ``help/un-comtrade-api.md``."""

UPSTREAM_NAMES: dict[str, str] = {
    "reporter_code": "reporterCode",
    "period": "period",
    "partner_code": "partnerCode",
    "partner2_code": "partner2Code",
    "cmd_code": "cmdCode",
    "flow_code": "flowCode",
    "customs_code": "customsCode",
    "mot_code": "motCode",
    "include_desc": "includeDesc",
    "max_records": "maxRecords",
}
"""Query parameters: the wrapper's argument to upstream's spelling, in the spec's order, and
``maxRecords``, which it does not list, after them."""


async def get_tariffline(
    type_code: str,
    freq_code: str,
    cl_code: str,
    *,
    reporter_code: str | None = None,
    period: str | None = None,
    partner_code: str | None = None,
    partner2_code: str | None = None,
    cmd_code: str | None = None,
    flow_code: str | None = None,
    customs_code: str | None = None,
    mot_code: str | None = None,
    include_desc: bool | None = None,
    max_records: int | None = None,
) -> Answer[TradeDataTarifflineResponse]:
    """Call ``data/v1/getTariffline`` with the parameters as upstream names them.

    Args:
        type_code: ``typeCode``, ``"C"`` goods, the one value the spec lists.
        freq_code: ``freqCode``, ``"A"`` annual or ``"M"`` monthly.
        cl_code: ``clCode``, the product classification, e.g. ``"HS"``.
        reporter_code: ``reporterCode``, comma-separated area codes, e.g. ``"757"``.
        period: ``period``, comma-separated ``YYYY`` or ``YYYYMM`` values.
        partner_code: ``partnerCode``, comma-separated area codes, e.g. ``"76"`` Brazil.
        partner2_code: ``partner2Code``, comma-separated area codes.
        cmd_code: ``cmdCode``, comma-separated product codes, e.g. ``"090111"``.
        flow_code: ``flowCode``, comma-separated flow codes, e.g. ``"M"``.
        customs_code: ``customsCode``, comma-separated customs procedure codes.
        mot_code: ``motCode``, comma-separated mode-of-transport codes.
        include_desc: ``includeDesc``, fill the ``*_desc`` fields.
        max_records: ``maxRecords``, at most this many rows.
    """
    return await client.get_answer(
        f"/{ENDPOINT}/{type_code}/{freq_code}/{cl_code}",
        params=upstream_query(
            UPSTREAM_NAMES,
            reporter_code=reporter_code,
            period=period,
            partner_code=partner_code,
            partner2_code=partner2_code,
            cmd_code=cmd_code,
            flow_code=flow_code,
            customs_code=customs_code,
            mot_code=mot_code,
            include_desc=include_desc,
            max_records=max_records,
        ),
        parse=TradeDataTarifflineResponse,
        endpoint=ENDPOINT,
    )
