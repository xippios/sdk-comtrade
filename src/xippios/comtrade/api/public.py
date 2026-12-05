"""The Public product's keyless twins of three ``data/v1`` operations, one module for the three.

Reference: ``docs/upstream/apidocs/public.json``, under the server
``https://comtradeapi.un.org/public/v1``: ``getMetadata`` ("Get Metadata (i.e., exchange
rate, publication notes) for specific datasets"), ``getDA`` ("Get Trade Data Availability")
and ``getDATariffline`` ("Get Tariffline Data Availability"). The Help Center names the
first two "preview metadata information" and "preview data availability"
(``help/un-comtrade-api.md``). Their operationIds are opaque hex ids, so each wrapper is
named from its path (conventions §2): ``get_metadata``, ``get_da`` and ``get_da_tariffline``,
the names of the wrappers of ``data/v1/getMetadata``, ``data/v1/getDa`` and
``data/v1/getDaTariffline``. So the three share this module, named after their service, and
their fixtures stand under ``public_<wrapper>`` (conventions §2 and §10).

The spec lists their three path parameters alone. Each wrapper sends ``reporterCode`` and
``period`` as the wrapper of the keyed ``data/v1/getMetadata`` does, which upstream honours
there (``docs/upstream/OBSERVED.md``, "``getMetadata`` honours ``reporterCode`` and
``period``").

Public, keyless: ``public.json``'s ``info`` says "No subscription key required", so each
call goes through the package's one client with ``auth=None`` and sends none, spends no daily
quota and takes the client's pace alone. The client's cache keeps no answer under
``public/v1``.
"""

from xippios.core import Answer

from xippios.comtrade._client import client
from xippios.comtrade.api._query import upstream_query
from xippios.comtrade.models import (
    DataAvailabilityResponse,
    DataAvailabilityTarifflineResponse,
    MetadataResponse,
)

__all__ = [
    "GET_DA",
    "GET_DA_TARIFFLINE",
    "GET_METADATA",
    "UPSTREAM_NAMES",
    "get_da",
    "get_da_tariffline",
    "get_metadata",
]

GET_METADATA = "public/v1/getMetadata"
"""``get_metadata``'s path under the server, as the Help Center names it."""

GET_DA = "public/v1/getDA"
"""``get_da``'s path under the server, as the Help Center names it."""

GET_DA_TARIFFLINE = "public/v1/getDATariffline"
"""``get_da_tariffline``'s path under the server, without its path parameters."""

UPSTREAM_NAMES: dict[str, str] = {"reporter_code": "reporterCode", "period": "period"}
"""Query parameters of the three, as the keyed ``getMetadata``'s wrapper sends them; not in
the spec."""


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
