"""``GET public/v1/previewTariffline/{typeCode}/{freqCode}/{clCode}``: tariff lines without a key.

Reference: ``docs/upstream/apidocs/public.json``, operation ``previewTariffline``
(operationId ``previewtariffline``, which restates the path, so the module is named from it,
conventions §2), under the server ``https://comtradeapi.un.org/public/v1``: "Get Tariffline
Data (limited selection)". Query parameters ``reporterCode``, ``period``, ``partnerCode``,
``partner2Code``, ``cmdCode``, ``flowCode``, ``customsCode`` and ``motCode``, in the spec's
order; the spec's ``clCode`` enum holds ``HS`` and its editions alone. The Help Center limits
a preview to "500 records and 1 single period and product per call"
(``help/subscriptions.md``).

Public, keyless: ``public.json``'s ``info`` says "No subscription key required", so the call
goes through the package's one client with ``auth=None`` and sends none, spends no daily
quota and takes the client's pace alone. The client's cache keeps no answer under
``public/v1``.
"""

from xippios.core import Answer

from xippios.comtrade._client import client
from xippios.comtrade.api._query import upstream_query
from xippios.comtrade.models import TradeDataTarifflineResponse

__all__ = ["ENDPOINT", "UPSTREAM_NAMES", "preview_tariffline"]

ENDPOINT = "public/v1/previewTariffline"
"""The operation's path under the server, without its path parameters."""

UPSTREAM_NAMES: dict[str, str] = {
    "reporter_code": "reporterCode",
    "period": "period",
    "partner_code": "partnerCode",
    "partner2_code": "partner2Code",
    "cmd_code": "cmdCode",
    "flow_code": "flowCode",
    "customs_code": "customsCode",
    "mot_code": "motCode",
}
"""Query parameters: the wrapper's argument to upstream's spelling, in the spec's order."""


async def preview_tariffline(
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
) -> Answer[TradeDataTarifflineResponse]:
    """Call ``public/v1/previewTariffline`` with the parameters as upstream names them.

    Args:
        type_code: ``typeCode``, ``"C"`` goods.
        freq_code: ``freqCode``, ``"A"`` annual or ``"M"`` monthly.
        cl_code: ``clCode``, ``"HS"`` or an HS edition.
        reporter_code: ``reporterCode``, comma-separated area codes, e.g. ``"757"``.
        period: ``period``, one ``YYYY`` or ``YYYYMM``.
        partner_code: ``partnerCode``, comma-separated area codes, e.g. ``"76"`` Brazil.
        partner2_code: ``partner2Code``, comma-separated area codes.
        cmd_code: ``cmdCode``, one product code, e.g. ``"090111"``.
        flow_code: ``flowCode``, comma-separated flows, e.g. ``"M"``.
        customs_code: ``customsCode``, comma-separated customs procedures, e.g. ``"C01"``.
        mot_code: ``motCode``, comma-separated modes of transport, e.g. ``"1000"``.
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
        ),
        auth=None,
        parse=TradeDataTarifflineResponse,
        endpoint=ENDPOINT,
    )
