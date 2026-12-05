"""``GET public/v1/preview/{typeCode}/{freqCode}/{clCode}``: final trade data without a key.

Reference: ``docs/upstream/apidocs/public.json``, operation ``preview`` (operationId
``get-preview``, which restates the path, so the module is named from it, conventions §2),
under the server ``https://comtradeapi.un.org/public/v1``: "Get Trade Data (limited
selection)". Query parameters ``reporterCode``, ``period`` ("Maximum 1 period for
preview"), ``partnerCode``, ``cmdCode`` ("Maximum 1 commodity code for preview") and
``flowCode``, in the spec's order. The Help Center names it "preview final data"
(``help/un-comtrade-api.md``) and limits a preview to "500 records and 1 single period and
product per call" (``help/subscriptions.md``).

Public, keyless: ``public.json``'s ``info`` says "No subscription key required", so the call
goes through the package's one client with ``auth=None`` and sends none, spends no daily
quota and takes the client's pace alone. The client's cache keeps no answer under
``public/v1``. The answer is the schema of ``data/v1/get``, ``TradeDataResponse``.
"""

from xippios.core import Answer

from xippios.comtrade._client import client
from xippios.comtrade.api._query import upstream_query
from xippios.comtrade.models import TradeDataResponse

__all__ = ["ENDPOINT", "UPSTREAM_NAMES", "preview"]

ENDPOINT = "public/v1/preview"
"""The operation as upstream names it in ``help/un-comtrade-api.md``."""

UPSTREAM_NAMES: dict[str, str] = {
    "reporter_code": "reporterCode",
    "period": "period",
    "partner_code": "partnerCode",
    "cmd_code": "cmdCode",
    "flow_code": "flowCode",
}
"""Query parameters: the wrapper's argument to upstream's spelling, in the spec's order."""


async def preview(
    type_code: str,
    freq_code: str,
    cl_code: str,
    *,
    reporter_code: str | None = None,
    period: str | None = None,
    partner_code: str | None = None,
    cmd_code: str | None = None,
    flow_code: str | None = None,
) -> Answer[TradeDataResponse]:
    """Call ``public/v1/preview`` with the parameters as upstream names them.

    Args:
        type_code: ``typeCode``, ``"C"`` goods or ``"S"`` services.
        freq_code: ``freqCode``, ``"A"`` annual or ``"M"`` monthly.
        cl_code: ``clCode``, the product classification, e.g. ``"HS"``.
        reporter_code: ``reporterCode``, comma-separated area codes, e.g. ``"757"``.
        period: ``period``, one ``YYYY`` or ``YYYYMM``.
        partner_code: ``partnerCode``, comma-separated area codes, e.g. ``"0"`` World.
        cmd_code: ``cmdCode``, one product code, e.g. ``"TOTAL"``.
        flow_code: ``flowCode``, comma-separated flows, e.g. ``"X"``.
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
        ),
        auth=None,
        parse=TradeDataResponse,
        endpoint=ENDPOINT,
    )
