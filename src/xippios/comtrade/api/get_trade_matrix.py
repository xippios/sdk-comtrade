"""``GET data/v1/getTradeMatrix/{typeCode}/{freqCode}/{clCode}``: the trade matrix, a year's trade.

Reference: ``docs/upstream/apidocs/comtrade.json``, operation ``getTradeMatrix``, whose id is
opaque; parameters in the order and spelling the spec lists them. No article of the Help
Center's snapshot names the operation. The answer is the schema of ``data/v1/get``,
``TradeDataResponse``, and what upstream answered the free key, beside the rows of that
operation, stands in ``docs/upstream/OBSERVED.md`` under "The trade matrix".
"""

from xippios.core import Answer

from xippios.comtrade._client import client
from xippios.comtrade.api._query import upstream_query
from xippios.comtrade.models import TradeDataResponse

__all__ = ["ENDPOINT", "UPSTREAM_NAMES", "get_trade_matrix"]

ENDPOINT = "data/v1/getTradeMatrix"
"""The operation as its path in the spec has it, under ``/data/v1``."""

UPSTREAM_NAMES: dict[str, str] = {
    "reporter_code": "reporterCode",
    "period": "period",
    "partner_code": "partnerCode",
    "cmd_code": "cmdCode",
    "flow_code": "flowCode",
    "aggregate_by": "aggregateBy",
    "include_desc": "includeDesc",
}
"""Query parameters: the wrapper's argument to upstream's spelling, in the spec's order."""


async def get_trade_matrix(
    type_code: str,
    freq_code: str,
    cl_code: str,
    *,
    reporter_code: str | None = None,
    period: str | None = None,
    partner_code: str | None = None,
    cmd_code: str | None = None,
    flow_code: str | None = None,
    aggregate_by: str | None = None,
    include_desc: bool | None = None,
) -> Answer[TradeDataResponse]:
    """Call ``data/v1/getTradeMatrix`` with the parameters as upstream names them.

    Args:
        type_code: ``typeCode``, ``"C"`` goods or ``"S"`` services.
        freq_code: ``freqCode``, ``"A"`` annual, the one the spec lists.
        cl_code: ``clCode``, "only TM (for trade matrix)".
        reporter_code: ``reporterCode``, comma-separated area codes, e.g. ``"757"``.
        period: ``period``, comma-separated years, "Year should be 4 digit year".
        partner_code: ``partnerCode``, comma-separated area codes, ``"0"`` is World.
        cmd_code: ``cmdCode``, comma-separated codes, "Commodity code S3 classification",
            e.g. ``"TOTAL,0,1"``.
        flow_code: ``flowCode``, ``"M"`` and ``"X"``, comma-separated, "Omit to not filter."
        aggregate_by: ``aggregateBy``, comma-separated parameter names.
        include_desc: ``includeDesc``, "Include descriptions of data variables".
    """
    return await client.get_answer(
        f"/{ENDPOINT}/{type_code}/{freq_code}/{cl_code}",
        params=upstream_query(
            UPSTREAM_NAMES,
            reporter_code=reporter_code,
            period=period,
            partner_code=partner_code,
            cmd_code=cmd_code,
            flow_code=flow_code,
            aggregate_by=aggregate_by,
            include_desc=include_desc,
        ),
        parse=TradeDataResponse,
        endpoint=ENDPOINT,
    )
