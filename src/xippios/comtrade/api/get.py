"""``GET data/v1/get/{typeCode}/{freqCode}/{clCode}``: final trade data in the basic layout.

Reference: ``docs/upstream/apidocs/comtrade.json``, operation ``get`` (operationId
``get-get``); parameters in the order and spelling the spec lists them. Three query
parameters the spec does not list are used as the Help Center and the official
``comtradeapicall`` package (1.3.2) use them: ``maxRecords`` caps the rows
(``help/un-comtrade-api.md`` shows ``maxrecords=500``), ``countOnly=true`` returns the
number of records instead of the rows, and ``mosCode`` filters services by mode of supply.
What upstream answers to them, and to a query that nothing matches, stands in
``docs/upstream/OBSERVED.md`` under "Trade data": "``maxRecords`` caps the rows", "The
count's own shape", "``mosCode`` filters, though no spec lists it" and "A code that upstream
does not have counts 0".

The ``countOnly`` answer has a different shape, ``data`` being a placeholder object rather
than a list, so it has its own function here, ``get_count_only``. Error shapes are mapped
once in ``xippios.comtrade._client.classify``.
"""

from xippios.core import Answer

from xippios.comtrade._client import client
from xippios.comtrade.api._query import upstream_query
from xippios.comtrade.models import TradeDataCountResponse, TradeDataResponse

__all__ = ["ENDPOINT", "UPSTREAM_NAMES", "get", "get_count_only"]

ENDPOINT = "data/v1/get"
"""The operation as upstream names it in ``help/un-comtrade-api.md``."""


def _path(type_code: str, freq_code: str, cl_code: str) -> str:
    return f"/{ENDPOINT}/{type_code}/{freq_code}/{cl_code}"


UPSTREAM_NAMES: dict[str, str] = {
    "reporter_code": "reporterCode",
    "period": "period",
    "partner_code": "partnerCode",
    "partner2_code": "partner2Code",
    "cmd_code": "cmdCode",
    "flow_code": "flowCode",
    "customs_code": "customsCode",
    "mot_code": "motCode",
    "mos_code": "mosCode",
    "aggregate_by": "aggregateBy",
    "breakdown_mode": "breakdownMode",
    "include_desc": "includeDesc",
    "max_records": "maxRecords",
}
"""Query parameters: the wrapper's argument to upstream's spelling, in the spec's order,
``mosCode`` and ``maxRecords``, which it does not list, after the arguments it lists beside
them."""


async def get(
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
    mos_code: str | None = None,
    aggregate_by: str | None = None,
    breakdown_mode: str | None = None,
    include_desc: bool | None = None,
    max_records: int | None = None,
) -> Answer[TradeDataResponse]:
    """Call ``data/v1/get`` with the parameters as upstream names them.

    Args:
        type_code: ``typeCode``, ``"C"`` goods or ``"S"`` services.
        freq_code: ``freqCode``, ``"A"`` annual or ``"M"`` monthly.
        cl_code: ``clCode``, the product classification, e.g. ``"HS"``.
        reporter_code: ``reporterCode``, comma-separated area codes, e.g. ``"757"``.
        period: ``period``, comma-separated ``YYYY`` or ``YYYYMM`` values.
        partner_code: ``partnerCode``, comma-separated area codes, ``"0"`` is World.
        partner2_code: ``partner2Code``, comma-separated area codes.
        cmd_code: ``cmdCode``, comma-separated product codes, e.g. ``"TOTAL"``.
        flow_code: ``flowCode``, comma-separated flow codes, e.g. ``"X"``.
        customs_code: ``customsCode``, comma-separated customs procedure codes.
        mot_code: ``motCode``, comma-separated mode-of-transport codes.
        mos_code: ``mosCode``, one mode of supply of a service.
        aggregate_by: ``aggregateBy``, comma-separated parameter names.
        breakdown_mode: ``breakdownMode``, ``"classic"`` or ``"plus"``.
        include_desc: ``includeDesc``, fill the ``*_desc`` fields.
        max_records: ``maxRecords``, at most this many rows.
    """
    return await client.get_answer(
        _path(type_code, freq_code, cl_code),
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
            mos_code=mos_code,
            aggregate_by=aggregate_by,
            breakdown_mode=breakdown_mode,
            include_desc=include_desc,
            max_records=max_records,
        ),
        parse=TradeDataResponse,
        endpoint=ENDPOINT,
    )


async def get_count_only(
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
    mos_code: str | None = None,
    aggregate_by: str | None = None,
    breakdown_mode: str | None = None,
    include_desc: bool | None = None,
) -> Answer[TradeDataCountResponse]:
    """Call ``data/v1/get`` with ``countOnly=true``: how many records the query returns.

    Same parameters as ``get`` without ``maxRecords``. Each call counts against the
    key's daily quota like a data call. A count over many reporters can take longer than
    a minute upstream (``docs/upstream/OBSERVED.md``, "A broad count can outlast a minute").
    """
    params = upstream_query(
        UPSTREAM_NAMES,
        reporter_code=reporter_code,
        period=period,
        partner_code=partner_code,
        partner2_code=partner2_code,
        cmd_code=cmd_code,
        flow_code=flow_code,
        customs_code=customs_code,
        mot_code=mot_code,
        mos_code=mos_code,
        aggregate_by=aggregate_by,
        breakdown_mode=breakdown_mode,
        include_desc=include_desc,
    )
    return await client.get_answer(
        _path(type_code, freq_code, cl_code),
        params={**params, "countOnly": "true"},
        parse=TradeDataCountResponse,
        endpoint=ENDPOINT,
    )
