"""The Public product's keyless twins of four ``data/v1`` operations, one module for the four.

Reference: ``docs/upstream/apidocs/public.json``, under the server
``https://comtradeapi.un.org/public/v1``: ``getMetadata`` ("Get Metadata (i.e., exchange
rate, publication notes) for specific datasets"), ``getDA`` ("Get Trade Data Availability"),
``getDATariffline`` ("Get Tariffline Data Availability") and ``getMBS`` ("The MBS data API
gives users access to historical time series of MBS trade tables"). The Help Center names the
first two "preview metadata information" and "preview data availability"
(``help/un-comtrade-api.md``). Their operationIds are opaque hex ids, so each wrapper is
named from its path (conventions §2): ``get_metadata``, ``get_da``, ``get_da_tariffline`` and
``get_mbs``, the names of the wrappers of ``data/v1/getMetadata``, ``data/v1/getDa``,
``data/v1/getDaTariffline`` and ``data/v1/getMBS``. So the four share this module, named after
their service, and their fixtures stand under ``public_<wrapper>`` (conventions §2 and §10).

The spec lists the three path parameters of the first three alone. Each of their wrappers sends
``reporterCode`` and ``period`` as the wrapper of the keyed ``data/v1/getMetadata`` does, which
upstream honours there (``docs/upstream/OBSERVED.md``, "``getMetadata`` honours
``reporterCode`` and ``period``"). ``getMBS`` has no path parameter, and the spec lists the
query parameters of its keyed twin, in the same order.

Public, keyless: ``public.json``'s ``info`` says "No subscription key required", so each
call goes through the package's one client with ``auth=None`` and sends none, spends no daily
quota and takes the client's pace alone. The client's cache keeps no answer under
``public/v1``.
"""

from xippios.core import Answer

from xippios.comtrade._client import client
from xippios.comtrade.api._query import upstream_query
from xippios.comtrade.api.get_mbs import UPSTREAM_NAMES as MBS_UPSTREAM_NAMES
from xippios.comtrade.models import (
    DataAvailabilityResponse,
    DataAvailabilityTarifflineResponse,
    MbsResponse,
    MetadataResponse,
)

__all__ = [
    "GET_DA",
    "GET_DA_TARIFFLINE",
    "GET_MBS",
    "GET_METADATA",
    "MBS_UPSTREAM_NAMES",
    "UPSTREAM_NAMES",
    "get_da",
    "get_da_tariffline",
    "get_mbs",
    "get_metadata",
]

GET_METADATA = "public/v1/getMetadata"
"""``get_metadata``'s path under the server, as the Help Center names it."""

GET_DA = "public/v1/getDA"
"""``get_da``'s path under the server, as the Help Center names it."""

GET_DA_TARIFFLINE = "public/v1/getDATariffline"
"""``get_da_tariffline``'s path under the server, without its path parameters."""

GET_MBS = "public/v1/getMBS"
"""``get_mbs``'s path under the server."""

UPSTREAM_NAMES: dict[str, str] = {"reporter_code": "reporterCode", "period": "period"}
"""Query parameters of the three datasets operations, as the keyed ``getMetadata``'s wrapper
sends them; not in the spec. ``get_mbs`` takes ``MBS_UPSTREAM_NAMES``, its keyed twin's, which
the spec lists."""


async def get_metadata(
    type_code: str,
    freq_code: str,
    cl_code: str,
    *,
    reporter_code: str | None = None,
    period: str | None = None,
) -> Answer[MetadataResponse]:
    """Call ``public/v1/getMetadata`` with the parameters as upstream names them.

    Args:
        type_code: ``typeCode``, ``"C"`` goods or ``"S"`` services.
        freq_code: ``freqCode``, ``"A"`` annual or ``"M"`` monthly.
        cl_code: ``clCode``, the classification, e.g. ``"HS"``.
        reporter_code: ``reporterCode``, comma-separated reporter codes, e.g. ``"757"``.
        period: ``period``, comma-separated ``YYYY`` or ``YYYYMM`` values.
    """
    return await client.get_answer(
        f"/{GET_METADATA}/{type_code}/{freq_code}/{cl_code}",
        params=upstream_query(UPSTREAM_NAMES, reporter_code=reporter_code, period=period),
        auth=None,
        parse=MetadataResponse,
        endpoint=GET_METADATA,
    )


async def get_da(
    type_code: str,
    freq_code: str,
    cl_code: str,
    *,
    reporter_code: str | None = None,
    period: str | None = None,
) -> Answer[DataAvailabilityResponse]:
    """Call ``public/v1/getDA`` with the parameters as upstream names them.

    Args:
        type_code: ``typeCode``, ``"C"`` goods or ``"S"`` services.
        freq_code: ``freqCode``, ``"A"`` annual or ``"M"`` monthly.
        cl_code: ``clCode``, the classification, e.g. ``"HS"``.
        reporter_code: ``reporterCode``, comma-separated reporter codes, e.g. ``"757"``.
        period: ``period``, comma-separated ``YYYY`` or ``YYYYMM`` values.
    """
    return await client.get_answer(
        f"/{GET_DA}/{type_code}/{freq_code}/{cl_code}",
        params=upstream_query(UPSTREAM_NAMES, reporter_code=reporter_code, period=period),
        auth=None,
        parse=DataAvailabilityResponse,
        endpoint=GET_DA,
    )


async def get_da_tariffline(
    type_code: str,
    freq_code: str,
    cl_code: str,
    *,
    reporter_code: str | None = None,
    period: str | None = None,
) -> Answer[DataAvailabilityTarifflineResponse]:
    """Call ``public/v1/getDATariffline`` with the parameters as upstream names them.

    Args:
        type_code: ``typeCode``, ``"C"`` goods or ``"S"`` services.
        freq_code: ``freqCode``, ``"A"`` annual or ``"M"`` monthly.
        cl_code: ``clCode``, the classification, e.g. ``"HS"``.
        reporter_code: ``reporterCode``, comma-separated reporter codes, e.g. ``"757"``.
        period: ``period``, comma-separated ``YYYY`` or ``YYYYMM`` values.
    """
    return await client.get_answer(
        f"/{GET_DA_TARIFFLINE}/{type_code}/{freq_code}/{cl_code}",
        params=upstream_query(UPSTREAM_NAMES, reporter_code=reporter_code, period=period),
        auth=None,
        parse=DataAvailabilityTarifflineResponse,
        endpoint=GET_DA_TARIFFLINE,
    )


async def get_mbs(
    *,
    series_type: str | None = None,
    year: str | None = None,
    country_code: str | None = None,
    period: str | None = None,
    period_type: str | None = None,
    table_type: str | None = None,
) -> Answer[MbsResponse]:
    """Call ``public/v1/getMBS`` with the parameters as upstream names them.

    Args:
        series_type: ``series_type``, e.g. ``"T35.A.V.$"``, optional here: upstream answered a
            call without it with the rows of both tables.
        year: ``year``, comma-separated years, "default = any".
        country_code: ``country_code``, comma-separated country codes, e.g. ``"842,392"``.
        period: ``period``, comma-separated ``YYYY`` or ``YYYYMM`` values.
        period_type: ``period_type``, ``"A"``, ``"Q"`` or ``"M"``.
        table_type: ``table_type``, ``"T35"`` or ``"T38"``, "default = any".
    """
    return await client.get_answer(
        f"/{GET_MBS}",
        params=upstream_query(
            MBS_UPSTREAM_NAMES,
            series_type=series_type,
            year=year,
            country_code=country_code,
            period=period,
            period_type=period_type,
            table_type=table_type,
        ),
        auth=None,
        parse=MbsResponse,
        endpoint=GET_MBS,
    )
