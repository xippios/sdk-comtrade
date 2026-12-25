"""Task functions, the public API: the adapters serve ``__all__`` (conventions §2).

``/add-endpoint`` adds them. Core builds the server from this module, which declares what
the server holds beside its tools (conventions §8, sdk-core ADR-0063, decision 7):
``MCP_INSTRUCTIONS``, ``MCP_CAPS`` and ``BULK_TASKS``.

``meta.endpoint`` is the operation as the Help Center names it (``data/v1/get``), or as
the Tools spec's server path and summary do (``tools/v1/getTradeBalance``), its path under
the spec's server where no article names it (``public/v1/getWorldShare``), or the
reference file a list comes from (``files/v1/app/reference/Reporters.json``), and
``meta.request`` the task's own arguments that were set, so ``get_data(**meta.request)``
repeats the call. ``meta.retrieved_at`` is the client's time of the answer, a wrapper's
``Answer.retrieved_at``, and the oldest of its reads for ``get_data`` (conventions §4).

The keyless twin of a keyed task takes the keyed task's name and ``_preview``, after the
Help Center's "preview final data", "preview metadata information" and "preview data
availability" (``get_metadata_preview`` beside ``get_metadata``), and the tasks of tariff
lines take upstream's word ``tariffline``, keyed or not (``get_tariffline_data`` beside
``get_tariffline_data_preview``). The ``_preview`` tasks send no key and spend no daily quota.

``meta.published_at`` stays ``None`` on every task. Data rows carry no publication date,
and where upstream does publish release dates it publishes one per reporter and period
(``getDa``, ``getMetadata``, ``getWorldShare``) or per release (``getComtradeReleases``),
each printed without a zone; ``getLiveUpdate`` carries pipeline times, not a publication
date. A single value for a whole result would be a guess.
The lists packaged with this version (``list_reporters``, ``list_partners``,
``list_codes``, ``list_classifications``) carry the time the package fetched them as
``meta.retrieved_at``, and ``meta.vintage`` stays ``None``: upstream gives the files no
release identifier (sdk-core ADR-0041, decision 1).

``get_data`` takes up to ``SERIES.value`` periods, core's ``Ceiling`` of ``errors.py``, and
sends more than ``MAX_PERIODS`` in calls of ``MAX_PERIODS``, counting every call before it
fetches any and fetching them through core's ``fetch_periods`` (sdk-core ADR-0054): 120 periods
in Python and over HTTP, and on the MCP server ``MCP_SERIES_PERIODS`` (24), which its
``--split-periods`` sets from 1 to 120 through the ceiling's two hooks below
(``mcp_add_options``, ``mcp_apply_options``). The entry point ``xippios-comtrade-mcp`` sets
the MCP ceiling, since core's ``main`` applies the option, and so does a host that serves
``xippios.comtrade.mcp.build()`` and applies its hooks with the tool set's
``option_defaults()``; a host that serves ``xippios.comtrade.mcp.server`` without them keeps
120. The ceiling is process-wide: a Python or HTTP call made in the MCP server's process meets
the MCP ceiling too.
"""

import dataclasses
import re
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from xippios.core import (
    PackagedCodes,
    PackagedList,
    QueryTooLarge,
    Result,
    ResultCap,
    ResultMeta,
    fetch_counted,
    fetch_periods,
    matches,
    names_codes,
    sync,
)

from xippios.comtrade import api
from xippios.comtrade._client import SOURCE
from xippios.comtrade.api.get import ENDPOINT
from xippios.comtrade.api.get_bilateral_data import ENDPOINT as GET_BILATERAL_DATA
from xippios.comtrade.api.get_comtrade_releases import ENDPOINT as GET_COMTRADE_RELEASES
from xippios.comtrade.api.get_da import ENDPOINT as GET_DA
from xippios.comtrade.api.get_da_tariffline import ENDPOINT as GET_DA_TARIFFLINE
from xippios.comtrade.api.get_live_update import ENDPOINT as GET_LIVE_UPDATE
from xippios.comtrade.api.get_mbs import ENDPOINT as GET_MBS
from xippios.comtrade.api.get_metadata import ENDPOINT as GET_METADATA
from xippios.comtrade.api.get_suv import ENDPOINT as GET_SUV
from xippios.comtrade.api.get_tariffline import ENDPOINT as GET_TARIFFLINE
from xippios.comtrade.api.get_trade_balance import ENDPOINT as GET_TRADE_BALANCE
from xippios.comtrade.api.get_trade_matrix import ENDPOINT as GET_TRADE_MATRIX
from xippios.comtrade.api.get_world_share import ENDPOINT as GET_WORLD_SHARE
from xippios.comtrade.api.preview import ENDPOINT as PREVIEW
from xippios.comtrade.api.preview_tariffline import ENDPOINT as PREVIEW_TARIFFLINE
from xippios.comtrade.codes import (
    CUSTOMS_CODES,
    FLOW_CODES,
    FREQ_CODES,
    MOT_CODES,
    PARTNERS,
    QTY_UNIT_CODES,
    REPORTERS,
)
from xippios.comtrade.errors import NARROW, RECORD_LIMIT, SERIES, over_mcp
from xippios.comtrade.models import (
    BilateralData,
    CodeValue,
    Commodity,
    ComtradeRelease,
    DataAvailability,
    DataAvailabilityTariffline,
    LiveUpdateRecord,
    MbsRecord,
    MetadataDataset,
    PartnerArea,
    Reference,
    Reporter,
    SuvRecord,
    TradeBalanceRecord,
    TradeDataItem,
    TradeDataRecord,
    TradeDataTarifflineRecord,
    WorldShare,
)
from xippios.comtrade.params import (
    PACKAGE,
    PACKAGED_LISTS,
    Codes,
    TextCodes,
    calls_of,
    check_cmd_codes,
    file_cmd_codes,
    joined,
    validate_bilateral_data,
    validate_classification_file,
    validate_code_list,
    validate_datasets,
    validate_get,
    validate_mbs,
    validate_preview,
    validate_reference_category,
    validate_suv,
    validate_tariffline,
    validate_trade_balance,
    validate_trade_matrix,
    validate_world_share,
)

__all__ = [
    "count_data",
    "get_bilateral_data",
    "get_comtrade_releases",
    "get_data",
    "get_data_availability",
    "get_data_availability_preview",
    "get_data_preview",
    "get_live_update",
    "get_mbs",
    "get_mbs_preview",
    "get_metadata",
    "get_metadata_preview",
    "get_suv",
    "get_tariffline_availability",
    "get_tariffline_availability_preview",
    "get_tariffline_data",
    "get_tariffline_data_preview",
    "get_trade_balance",
    "get_trade_matrix",
    "get_world_share",
    "list_classifications",
    "list_codes",
    "list_commodities",
    "list_partners",
    "list_reporters",
    "list_trade_data_items",
]

MCP_INSTRUCTIONS = (
    "UN Comtrade via xippios. Tools are read-only. Where list tools (comtrade_list_*) "
    "exist, call them first to find valid values, then query."
)
"""The server's instructions, which core hands every client (sdk-core ADR-0063, decision 7)."""

# A task named here is Python-only: no tool, no route; the adapters skip it
# (sdk-core ADR-0040 decision 4).
BULK_TASKS: frozenset[str] = frozenset()

# Result caps of their own, keyed by the task function's name (conventions §8,
# sdk-core ADR-0038): the reporter (256) and partner (310) tables reach an agent whole; a
# classification file (8,262 HS codes) cannot, and its note tells the agent to search. One
# period's world share for every reporter (214 rows, 131 KB for 2023, each time's printed
# text beside its reading) reaches an agent whole too, under 150,000 bytes, which keeps
# room for about 250 rows as 100,000 did before the texts, where the default cap cuts it
# at 102 rows, dropping the USA (842): upstream sends the available rows first, by reporter
# code, then the unavailable ones in an order the recording does not explain. No cap is
# paged: an answer of get_data can pass the cache's bound of 8 MiB, core's
# cache_max_bytes, which the client keeps, and a continuation past it would send its data
# request again, a keyed call, while the cache keeps its count for 300 s (conventions §8,
# sdk-core ADR-0061, decision 9).
MCP_CAPS: Mapping[str, ResultCap] = {
    "list_reporters": ResultCap(max_rows=400, max_bytes=100_000),
    "list_partners": ResultCap(max_rows=400, max_bytes=100_000),
    "list_commodities": ResultCap(
        max_rows=400,
        max_bytes=100_000,
        note='search by code or text, e.g. search="0901" or search="coffee", to see the rest',
    ),
    "get_world_share": ResultCap(
        max_rows=400,
        max_bytes=150_000,
        note='narrow by reporter_code (e.g. "842") or period (e.g. "2023") to see the rest',
    ),
}

mcp_add_options = SERIES.add_options
"""Add ``--split-periods PERIODS`` to the MCP server's command line, a hook of core's ``main``."""

mcp_apply_options = SERIES.apply_options
"""Set ``get_data``'s ceiling from ``--split-periods``, a hook of core's ``main`` under its
signature, ``mcp_apply_options(namespace) -> None``; a value outside 1 to 120 raises
``InvalidRequestError``, which ``main`` turns into exit status 2."""

REFERENCE = "files/v1/app/reference"
"""Where upstream serves the reference files; ``meta.endpoint`` of the list tasks."""

NOTED_LISTS: frozenset[str] = frozenset({"freqCode"})
"""The packaged lists whose ``list_codes`` answer names, in ``meta.notes``, the rows they leave out.

``freqCode``'s note names the row ``Q`` of ``Frequency.json`` that the list leaves out, and
the refusal of ``freq_code="Q"`` sends the caller to ``list_codes('freqCode')``
(https://github.com/xippios/sdk-comtrade/issues/81).
"""

LEFT_OUT = re.compile(r"\S+ \([^)]*\) left out: a row of \S+ that the enum does not list\.")
"""A sentence of a list's note on a row of upstream's file that the list leaves out.

``scripts/refresh_reference.py`` writes one per row, ``"Q (Quarterly) left out: a row of
Frequency.json that the enum does not list."``, after the note's sentence on where the
list's rows come from. Each is one fact of the answer, a note of its own (conventions §4);
the sentence on the rows' origin is the list's provenance and stays out of ``meta.notes``.
"""


DATA_CODES: Mapping[str, PackagedCodes] = {
    "freq_code": FREQ_CODES,
    "reporter_code": REPORTERS,
    "partner_code": PARTNERS,
    "partner2_code": PARTNERS,
    "flow_code": FLOW_CODES,
    "customs_code": CUSTOMS_CODES,
    "mot_code": MOT_CODES,
}
"""The code arguments of ``data/v1/get`` that a packaged list names, for ``names_codes``.

Every answer names the codes it was called with in ``meta.names``, so an answer without
rows names what the call asked for (sdk-core ADR-0067, decision 3).
"""

COUNTED_NONE = "UN Comtrade counted no record for the query, so no data request was sent."
"""``get_data``'s note after a count of 0: a code UN Comtrade does not have counts 0 too.

https://github.com/xippios/sdk-comtrade/issues/32; the empty list and its note answer no
data (https://github.com/xippios/sdk-usda-esr/issues/88).
"""


@dataclasses.dataclass(frozen=True)
class _Call:
    """The periods of one call of ``get_data`` past ``MAX_PERIODS`` periods, in the caller's form.

    Core's ``fetch_periods`` names the call that failed, and the calls answered before it, by
    their ``str``: the first period and the last, ``2010 to 2021``, or a call's one period.
    """

    periods: tuple[str | int, ...]

    def __str__(self) -> str:
        first, last = self.periods[0], self.periods[-1]
        return str(first) if len(self.periods) == 1 else f"{first} to {last}"


def _without_rows(missing: list[str], asked: int) -> str:
    """``get_data``'s note past ``MAX_PERIODS`` periods: those that no row of the answer holds."""
    listed = ", ".join(missing)
    return f"UN Comtrade answered no row for {len(missing)} of the {asked} periods: {listed}."


def _counts_sent(counts: list[tuple[_Call, int]]) -> str:
    """What closes ``QueryTooLarge`` past ``MAX_PERIODS`` periods: the counts sent, each named.

    Its first sentence says what was sent, as a refusal after a request of the call does
    (conventions §5; sdk-core ADR-0054, amendment 2026-11-22), the rest what narrows the query.
    """
    named = ", ".join(f"{call} counting {number:,}" for call, number in counts)
    return (
        f"The counts of the {len(counts)} calls were sent, {named}, and no data fetched. "
        f"get_data returns at most {RECORD_LIMIT:,} records over all its calls, as one call "
        "does: ask for fewer periods, then narrow by reporter or raise the aggregation level "
        "(for example cmd_code 'AG2' instead of 'AG6'), and check each part with count_data "
        f"{over_mcp('count_data')}."
    )


async def _series(
    request: dict[str, Any], sent: dict[str, Any], calls: list[list[str | int]]
) -> Result[list[TradeDataRecord]]:
    """``get_data`` past ``MAX_PERIODS`` periods: every call counted, then each fetched in order.

    Both passes go through core's ``fetch_periods`` over the calls, each of ``sent`` with its
    periods: every call is counted before the first is fetched, so a total above
    ``RECORD_LIMIT`` raises ``QueryTooLarge`` naming each call's count before any data is
    fetched, and a call that counts 0 is not fetched. A request after the first that fails
    raises its error, its message naming the calls answered before it by their periods, and
    returns nothing (sdk-core ADR-0054, decision 6). The rows come call after call, each
    call's in upstream's order. The counts are not summed into ``meta.total``, which stays
    ``None`` (conventions §4), a note names the periods that no row holds, and
    ``meta.retrieved_at`` is the oldest answer's time.
    """
    reads: list[datetime] = []

    def query(call: _Call) -> dict[str, Any]:
        return {**sent, "period": ",".join(str(period) for period in call.periods)}

    async def count(call: _Call) -> int:
        answer = await api.get_count_only(**query(call))
        reads.append(answer.retrieved_at)
        return answer.payload.count

    async def fetch(call: _Call) -> list[TradeDataRecord]:
        answer = await api.get(**query(call))
        reads.append(answer.retrieved_at)
        return answer.payload.data

    counts = await fetch_periods([_Call(tuple(call)) for call in calls], count)
    total = sum(number for _, number in counts)
    if total > RECORD_LIMIT:
        raise QueryTooLarge(total, limit=RECORD_LIMIT, narrow=_counts_sent(counts), source=SOURCE)
    fetched = await fetch_periods([call for call, number in counts if number], fetch)
    rows = [row for _, answered in fetched for row in answered]
    notes = [COUNTED_NONE] if total == 0 else []
    held = {row.period for row in rows}
    asked = [str(period) for call in calls for period in call]
    missing = [period for period in asked if period not in held]
    if total and missing:
        notes.append(_without_rows(missing, len(asked)))
    return Result(data=rows, meta=_meta(request, min(reads), notes=notes))


def _sample(total: int, max_records: int, rows: int) -> str:
    """``get_data``'s note where ``max_records`` is below the count: the rows are a sample.

    https://github.com/xippios/sdk-comtrade/issues/26; upstream caps the rows at
    ``maxRecords`` (``docs/upstream/OBSERVED.md``, "``maxRecords`` caps the rows").
    """
    return (
        f"UN Comtrade counted {total:,} records for the query, and max_records={max_records} "
        f"returned {rows:,} of them: a sample, not the whole query."
    )


async def _check_cmd_codes(
    cl_code: str, cmd_code: TextCodes | None, *, every: bool = False
) -> None:
    """Check the product codes of ``cmd_code`` against the classification file of ``cl_code``.

    Only where a code needs the file (``params.file_cmd_codes``, ``every`` for the tasks of
    ``data/v1/get``, which take ``ALL`` without it): it is fetched without the
    key, as ``list_commodities`` fetches it, and the client's cache keeps it for the life of
    the process. A task calls this after its validator, so that every refusal that needs no
    request comes first and says that nothing was sent, and before its keyed call
    (https://github.com/xippios/sdk-comtrade/issues/32).

    Raises:
        InvalidRequestError: A code the file lacks (``params.check_cmd_codes``).
    """
    codes = file_cmd_codes(cl_code, cmd_code, every=every)
    if not codes:
        return
    fetched = await api.reference(f"{cl_code}.json", Commodity)
    check_cmd_codes(cl_code, codes, {row.id: row.text for row in fetched.payload})


def _meta(
    request: dict[str, Any],
    retrieved_at: datetime,
    *,
    total: int | None = None,
    notes: list[str] | None = None,
) -> ResultMeta:
    return ResultMeta(
        source=SOURCE,
        endpoint=ENDPOINT,
        request=request,
        retrieved_at=retrieved_at,
        total=total,
        notes=notes or [],
    )


@names_codes(**DATA_CODES)
async def count_data_async(
    type_code: str,
    freq_code: str,
    cl_code: str,
    *,
    reporter_code: Codes | None = None,
    period: Codes | None = None,
    partner_code: Codes | None = None,
    partner2_code: Codes | None = None,
    cmd_code: TextCodes | None = None,
    flow_code: TextCodes | None = None,
    customs_code: TextCodes | None = None,
    mot_code: TextCodes | None = None,
    mos_code: str | None = None,
    aggregate_by: TextCodes | None = None,
    breakdown_mode: str | None = None,
    include_desc: bool | None = None,
) -> Result[int]:
    """Count the UN Comtrade trade records a query would return, without fetching them.

    The same request as ``get_data`` with upstream's ``countOnly``. One call sends at most
    2 requests, 8 attempts with retries: the classification file of a product code, without
    the key and once per process, then the keyed count. ``get_data`` returns at most
    100,000 records, so count first and split a larger query. A count of 0 means no data
    matches: an unreported period, a code that is not a reporter, a flow the reporter does
    not record. Every count costs one call of the key's daily quota (500 on a free key).
    Arguments are checked before the keyed call, and the first problem is refused: an
    unknown reporter, partner, customs or transport code raises ``UnknownCode``, an
    ``InvalidRequestError`` naming the packaged list, its fetch date and the closest code
    (756 names 757, Switzerland), an unknown product code ``InvalidRequestError`` with the
    closest codes of its file.

    Args:
        type_code: ``"C"`` goods or ``"S"`` services.
        freq_code: ``"A"`` annual or ``"M"`` monthly.
        cl_code: Product classification: ``"HS"`` (all HS editions as reported), SITC
            ``"SS"``, ``"S1"`` to ``"S4"``, BEC ``"B4"``, ``"B5"``, for services EBOPS
            ``"EB"``, ``"EB02"``, ``"EB10"``, ``"EB10S"``; also ``"BE"`` and ``"TM"``, which
            the spec lists and upstream accepts. ``"BE"`` and ``"EB10S"`` are unproven: no
            recorded count found a row in them. An HS edition, ``"H0"`` to ``"H6"``, is
            refused before the call, since upstream answered each with HTTP 500 where a
            reporter used it: ask for ``"HS"``, whose rows carry the edition the reporter
            used, e.g. ``classification_code`` ``"H6"`` for Switzerland 2023.
        reporter_code: Reporting areas as UN Comtrade's numeric codes, one or a list, e.g.
            ``"757"`` Switzerland, ``842`` USA, ``"276"`` Germany, ``"156"`` China,
            ``[757, 842]``, as ``list_reporters`` lists them. Some differ from ISO numeric
            codes: Switzerland is 757, not 756. Omit for every reporter.
        period: Years ``"2023"`` (annual) or months ``"202305"`` (monthly), one or a list
            of at most 12, e.g. ``["2021", "2022", "2023"]``. A month with ``freq_code``
            ``"A"`` or a year with ``"M"`` is refused before the call, since upstream
            answers either with no row.
        partner_code: Partner areas, one or a list, as ``list_partners`` lists them:
            ``"0"`` World (the total over all partners), ``"276"`` Germany. Omit for every
            partner, one row each.
        partner2_code: Second partner (consignment) areas, one or a list, codes of
            ``list_partners``; ``"0"`` is the total.
        cmd_code: Product codes of ``cl_code``, one or a list, as
            ``list_commodities(cl_code)`` lists them: ``"TOTAL"`` for all goods,
            ``"ALL"`` for every product code of the classification (Switzerland's 2023
            exports count 50,644 records with it, 32 with ``"TOTAL"``), ``"AG2"``,
            ``"AG4"``, ``"AG6"`` for every code at that level, codes such as
            ``"0901"`` or ``"090111"``, wildcards such as ``"27??"`` (every four-digit code
            under 27) or ``"27*"``. For services the classification files name ``"200"``
            (EB, EB02, EB10) or ``"S"`` (EB10S) as the total; recorded counts confirm
            ``"200"`` on EB10 and EB02, where ``"TOTAL"`` counted 0 (EB10). A code that
            the classification file of ``cl_code`` lacks, or a wildcard that begins none of
            its codes, raises ``InvalidRequestError`` with the closest codes before the
            keyed call; the file is fetched once per process, without the key, and not for
            ``"TOTAL"``, ``"ALL"`` or ``"AG1"`` to ``"AG6"``. ``"BE"`` and ``"TM"`` have no
            file, so their codes are checked by shape alone.
        flow_code: Trade flows, one or a list: ``"X"`` exports, ``"M"`` imports,
            ``"RX"`` re-exports, ``"RM"`` re-imports, also ``"DX"``, ``"FM"``, ``"MIP"``,
            ``"MOP"``, ``"XIP"``, ``"XOP"``, ``"MIF"``, ``"XIF"``; e.g. ``["M", "X"]``.
            ``"MIF"`` and ``"XIF"`` are unproven: no recorded count found a row in them.
        customs_code: Customs procedures, one or a list: ``"C00"`` the total, ``"C01"``
            clearance for home use, ``"C03"`` outright exportation. Omit for every
            procedure, one row each.
        mot_code: Modes of transport, one or a list: ``"0"`` the total, ``"1000"`` air,
            ``"2100"`` sea, ``"3100"`` railway, ``"3200"`` road, ``"9100"`` pipelines and
            cables. Omit for every mode, one row each.
        mos_code: A service's mode of supply, ``"0"`` to ``"4"``, the values a recording
            shows filtering: Switzerland's 2023 service exports in ``"EB10"`` counted one
            row with ``"0"`` and none with ``"1"`` to ``"4"``. Any other value, ``"Mode 1"``
            to ``"Mode 4"`` of ``list_codes("mosCode")`` among them, is refused before the
            call, since upstream answered ``"Mode 1"`` with HTTP 400.
        aggregate_by: Upstream parameters to aggregate the results over, one or a list
            from ``cmdCode``, ``period``, ``partnerCode``, ``partner2Code``,
            ``reporterCode``, ``customsCode``, ``motCode``; e.g. ``"cmdCode"`` sums the
            products of ``"AG2"`` into one row per remaining breakdown. The aggregated
            parameters come back as ``-2`` (``cmd_code`` ``"-2"``, ``partner_code`` -2)
            with ``classification_code`` ``"GG"``; the count matches the rows.
        breakdown_mode: ``"plus"``, upstream's default (omitting it gives the same rows):
            every customs procedure, mode of transport and second partner;
            ``"classic"``: only the total row (``partner2_code`` 0, ``customs_code``
            ``"C00"``, ``mot_code`` 0).
        include_desc: Upstream's ``includeDesc``, "Include descriptions of data
            variables": fills the ``*_iso`` and ``*_desc`` fields of ``get_data`` rows;
            sent on as given.
    """
    request = validate_get(
        type_code,
        freq_code,
        cl_code,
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
    await _check_cmd_codes(cl_code, cmd_code, every=True)
    sent = joined(request)
    answer = await api.get_count_only(**sent)
    return Result(data=answer.payload.count, meta=_meta(request, answer.retrieved_at))


@names_codes(**DATA_CODES)
async def get_data_async(
    type_code: str,
    freq_code: str,
    cl_code: str,
    *,
    reporter_code: Codes | None = None,
    period: Codes | None = None,
    partner_code: Codes | None = None,
    partner2_code: Codes | None = None,
    cmd_code: TextCodes | None = None,
    flow_code: TextCodes | None = None,
    customs_code: TextCodes | None = None,
    mot_code: TextCodes | None = None,
    mos_code: str | None = None,
    aggregate_by: TextCodes | None = None,
    breakdown_mode: str | None = None,
    include_desc: bool | None = None,
    max_records: int | None = None,
) -> Result[list[TradeDataRecord]]:
    """Fetch UN Comtrade final trade data for one query, up to 100,000 records.

    Up to 12 periods, one call sends at most 3 requests, 12 attempts with retries: the
    classification file of a product code, without the key and once per process, then the
    keyed count, as ``count_data``, and the keyed data. Up to 120 periods, 24 over MCP, go in
    calls of 12, all counted before any is fetched: at most 21 requests, 84 attempts, and 5,
    20 for 24. A count of 0 returns an empty list and a note without the data request, and a
    count above 100,000, of the query or its calls together, raises ``QueryTooLarge`` before
    any data is fetched, since upstream would cut the rows past 100,000 unsaid, unless
    ``max_records`` asks for a sample. ``meta.total`` is the count, ``None`` past 12 periods.
    Rows carry every field of upstream's ``TradeDataRecord`` in snake_case. Arguments are
    checked before any keyed call; an unknown reporter, partner, customs or transport code
    raises ``UnknownCode``.

    Args:
        type_code: ``"C"`` goods or ``"S"`` services.
        freq_code: ``"A"`` annual or ``"M"`` monthly.
        cl_code: Product classification: ``"HS"`` (all HS editions as reported), SITC
            ``"SS"``, ``"S1"`` to ``"S4"``, BEC ``"B4"``, ``"B5"``, for services EBOPS
            ``"EB"``, ``"EB02"``, ``"EB10"``, ``"EB10S"``; also ``"BE"`` and ``"TM"``, which
            the spec lists and upstream accepts. ``"BE"`` and ``"EB10S"`` are unproven: no
            recorded count found a row in them. ``"TM"``, the trade matrix, holds the rows of
            ``get_trade_matrix``, each field alike in the one query recorded on both
            operations, Switzerland's 2023 exports to the World. An HS edition, ``"H0"`` to
            ``"H6"``, is refused before the call, since upstream answered each with HTTP 500
            where a reporter used it: ask for ``"HS"``, whose rows carry the edition the
            reporter used, e.g. ``classification_code`` ``"H6"`` for Switzerland 2023.
        reporter_code: Reporting areas as UN Comtrade's numeric codes, one or a list, e.g.
            ``"757"`` Switzerland, ``842`` USA, ``"276"`` Germany, ``"156"`` China,
            ``[757, 842]``, as ``list_reporters`` lists them. Some differ from ISO numeric
            codes: Switzerland is 757, not 756. Omit for every reporter.
        period: Years ``"2023"`` (annual) or months ``"202305"`` (monthly), one or a list
            of at most 120, e.g. ``["2021", "2022", "2023"]``; the MCP server takes 24
            unless its ``--split-periods`` sets another, from 1 to 120. More than 12 go in
            calls of 12, in the order given, each counted before any is fetched, so a total
            above 100,000 raises ``QueryTooLarge`` naming each call's count before any data
            is fetched, and a call that counts 0 is not fetched. The rows come call after
            call, each call's in upstream's order. A call after the first that fails raises
            its error naming the periods answered before it, and nothing is returned.
            ``meta.notes`` names the periods that no row holds: a period that UN Comtrade has
            not released answers no row, as a period without trade does. A period listed
            twice, ``"2023"`` and ``2023`` among them, is refused before the call, since past
            12 periods its calls would return its rows twice. A month with ``freq_code``
            ``"A"`` or a year with ``"M"`` is refused before the call, since upstream answers
            either with no row.
        partner_code: Partner areas, one or a list, as ``list_partners`` lists them:
            ``"0"`` World (the total over all partners), ``"276"`` Germany. Omit for every
            partner, one row each.
        partner2_code: Second partner (consignment) areas, one or a list, codes of
            ``list_partners``; ``"0"`` is the total.
        cmd_code: Product codes of ``cl_code``, one or a list, as
            ``list_commodities(cl_code)`` lists them: ``"TOTAL"`` for all goods,
            ``"ALL"`` for every product code of the classification (Switzerland's 2023
            exports count 50,644 records with it, 32 with ``"TOTAL"``), ``"AG2"``,
            ``"AG4"``, ``"AG6"`` for every code at that level, codes such as
            ``"0901"`` or ``"090111"``, wildcards such as ``"27??"`` (every four-digit code
            under 27) or ``"27*"``. For services the classification files name ``"200"``
            (EB, EB02, EB10) or ``"S"`` (EB10S) as the total; recorded counts confirm
            ``"200"`` on EB10 and EB02, where ``"TOTAL"`` counted 0 (EB10). A code that
            the classification file of ``cl_code`` lacks, or a wildcard that begins none of
            its codes, raises ``InvalidRequestError`` with the closest codes before the
            keyed call; the file is fetched once per process, without the key, and not for
            ``"TOTAL"``, ``"ALL"`` or ``"AG1"`` to ``"AG6"``. ``"BE"`` and ``"TM"`` have no
            file, so their codes are checked by shape alone.
        flow_code: Trade flows, one or a list: ``"X"`` exports, ``"M"`` imports,
            ``"RX"`` re-exports, ``"RM"`` re-imports, also ``"DX"``, ``"FM"``, ``"MIP"``,
            ``"MOP"``, ``"XIP"``, ``"XOP"``, ``"MIF"``, ``"XIF"``; e.g. ``["M", "X"]``.
            ``"MIF"`` and ``"XIF"`` are unproven: no recorded count found a row in them.
        customs_code: Customs procedures, one or a list: ``"C00"`` the total, ``"C01"``
            clearance for home use, ``"C03"`` outright exportation. Omit for every
            procedure, one row each.
        mot_code: Modes of transport, one or a list: ``"0"`` the total, ``"1000"`` air,
            ``"2100"`` sea, ``"3100"`` railway, ``"3200"`` road, ``"9100"`` pipelines and
            cables. Omit for every mode, one row each.
        mos_code: A service's mode of supply, ``"0"`` to ``"4"``, the values a recording
            shows filtering: Switzerland's 2023 service exports in ``"EB10"`` counted one
            row with ``"0"`` and none with ``"1"`` to ``"4"``. Any other value, ``"Mode 1"``
            to ``"Mode 4"`` of ``list_codes("mosCode")`` among them, is refused before the
            call, since upstream answered ``"Mode 1"`` with HTTP 400.
        aggregate_by: Upstream parameters to aggregate the results over, one or a list
            from ``cmdCode``, ``period``, ``partnerCode``, ``partner2Code``,
            ``reporterCode``, ``customsCode``, ``motCode``; e.g. ``"cmdCode"`` sums the
            products of ``"AG2"`` into one row per remaining breakdown. The aggregated
            parameters come back as ``-2`` (``cmd_code`` ``"-2"``, ``partner_code`` -2)
            with ``classification_code`` ``"GG"``; the count matches the rows. ``"period"``
            is refused before the call with more than 12 periods, which upstream would sum
            within each call of 12 apart.
        breakdown_mode: ``"plus"``, upstream's default (omitting it gives the same rows):
            every customs procedure, mode of transport and second partner;
            ``"classic"``: only the total row (``partner2_code`` 0, ``customs_code``
            ``"C00"``, ``mot_code`` 0). Leaving out ``partner2_code``, ``customs_code``
            and ``mot_code`` returns every breakdown; the row with ``partner2_code`` 0,
            ``customs_code`` ``"C00"`` and ``mot_code`` 0 is the total.
        include_desc: Upstream's ``includeDesc``, "Include descriptions of data
            variables": fills ``reporter_iso``/``reporter_desc``, the partner and second
            partner ones, ``flow_desc``, ``cmd_desc``, ``customs_desc``, ``mot_desc``, the
            quantity unit abbreviations, ``aggr_level`` and ``is_leaf``; without it they
            are ``None``.
        max_records: At most this many rows, 1 to 100,000, upstream's ``maxRecords``. The
            count still comes first and gives ``meta.total``; a count above
            ``max_records`` is no refusal, and a note says that the rows are a sample,
            not the whole query. Refused before the call with more than 12 periods, since
            it would cap each call of 12 apart.
    """
    request = validate_get(
        type_code,
        freq_code,
        cl_code,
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
        series=True,
    )
    await _check_cmd_codes(cl_code, cmd_code, every=True)
    sent = joined(request)
    calls = calls_of(period)
    if len(calls) > 1:
        return await _series(request, sent, calls)
    counted = {name: value for name, value in sent.items() if name != "max_records"}
    reads: list[datetime] = []

    async def count() -> int:
        answer = await api.get_count_only(**counted)
        reads.append(answer.retrieved_at)
        return answer.payload.count

    async def fetch() -> list[TradeDataRecord]:
        answer = await api.get(**sent)
        reads.append(answer.retrieved_at)
        return answer.payload.data

    if max_records is None:
        rows, total = await fetch_counted(
            count, fetch, limit=RECORD_LIMIT, empty=[], narrow=NARROW, source=SOURCE
        )
    else:
        total = await count()
        rows = await fetch() if total else []
    notes = [COUNTED_NONE] if total == 0 else []
    if max_records is not None and total > max_records:
        notes.append(_sample(total, max_records, len(rows)))
    return Result(data=rows, meta=_meta(request, min(reads), total=total, notes=notes))


@names_codes(freq_code=FREQ_CODES, reporter_code=REPORTERS)
async def get_data_availability_async(
    type_code: str,
    freq_code: str,
    cl_code: str,
    *,
    reporter_code: Codes | None = None,
    period: Codes | None = None,
    published_date_from: str | None = None,
    published_date_to: str | None = None,
) -> Result[list[DataAvailability]]:
    """List the UN Comtrade datasets a query covers, per reporter and period, with release dates.

    Upstream's ``getDa``: which reporters have published data for which periods, in which
    classification, how many records each dataset holds and when it was first and last
    released (``first_released``, ``last_released``, naive datetimes, each beside its text
    as upstream prints it, ``first_released_text``, ``last_released_text``). One call. A
    period nobody reported returns an empty list. Arguments are checked before the call; an
    unknown reporter code raises ``UnknownCode``, an ``InvalidRequestError`` naming the
    packaged list and the closest area, another mistake ``InvalidRequestError`` naming the
    closest valid value.

    Args:
        type_code: ``"C"`` goods or ``"S"`` services.
        freq_code: ``"A"`` annual or ``"M"`` monthly.
        cl_code: Classification: ``"HS"`` for the data as reported (Switzerland 2023 is
            an ``"H6"`` dataset), an HS edition ``"H0"`` to ``"H6"``, SITC ``"S1"`` to
            ``"S4"``, ``"BE"``, for services ``"EB"``, ``"EB02"``, ``"EB10"``.
        reporter_code: Reporters, one or a list, as ``list_reporters`` lists them:
            ``"757"`` Switzerland, ``"842"`` USA, ``"276"`` Germany, ``"156"`` China,
            ``[757, 842]``. Omit for every reporter (169 datasets for 2023, annual HS).
        period: Years ``"2023"`` or months ``"202305"``, one or a list, e.g.
            ``["2021", "2022", "2023"]``; unlike ``get_data``, more than 12 are accepted.
            A month with ``freq_code`` ``"A"`` or a year with ``"M"`` is refused before
            the call, since upstream answers either with no dataset.
        published_date_from: Upstream's ``publishedDateFrom``, a day ``"2024-01-01"``:
            datasets published from then on. A dataset revised in the range counts
            (Switzerland 2022, first released in 2023 and revised in 2024, is in 2024).
        published_date_to: Upstream's ``publishedDateTo``, a day ``"2024-12-31"``.
    """
    request = validate_datasets(
        type_code,
        freq_code,
        cl_code,
        reporter_code=reporter_code,
        period=period,
        published_date_from=published_date_from,
        published_date_to=published_date_to,
    )
    answer = await api.get_da(**joined(request))
    meta = ResultMeta(
        source=SOURCE, endpoint=GET_DA, request=request, retrieved_at=answer.retrieved_at
    )
    return Result(data=answer.payload.data, meta=meta)


def _may_hold_more(
    rows: int,
    max_records: int | None,
    *,
    uncounted: str = "no count of UN Comtrade's tells how many",
) -> str | None:
    """The note of an answer whose rows reach the most the call asked for: more may match.

    ``get_tariffline_data``, ``get_suv``, ``get_mbs`` and ``get_trade_matrix`` carry it. No count
    of UN Comtrade's tells the rows of a query of tariff lines: ``countOnly`` counted 10 records
    for a query that answered 47 rows (``docs/upstream/OBSERVED.md``, "The free key reaches the
    tariff lines"), and the specs of ``getSUV`` and of ``getMBS`` list no count. That of
    ``getTradeMatrix`` lists none either, but ``count_data`` counts the rows of ``data/v1/get`` in
    ``TM``, so its note says ``uncounted`` of the operation alone. So an answer of ``max_records``
    rows may hold less than the query, and so may one of ``RECORD_LIMIT``, the most UN Comtrade
    serves in one call, past which it cut the answers of ``data/v1/get`` without a word ("Over
    100,000 records the answer is cut without a word";
    https://github.com/xippios/sdk-comtrade/issues/24). The note is that fact alone, one sentence,
    and says no more of what to do (conventions §4).
    """
    if max_records is not None:
        if rows < max_records:
            return None
        return (
            f"UN Comtrade returned {rows:,} records, the most that max_records={max_records} "
            "asks for: the query may hold more, and no count of UN Comtrade's tells how many."
        )
    if rows < RECORD_LIMIT:
        return None
    return (
        f"UN Comtrade returned {rows:,} records, the most it serves in one call: the query may "
        f"hold more, cut without a word, and {uncounted}."
    )


@names_codes(**DATA_CODES)
async def get_tariffline_data_async(
    type_code: str,
    freq_code: str,
    cl_code: str,
    *,
    reporter_code: Codes | None = None,
    period: Codes | None = None,
    partner_code: Codes | None = None,
    partner2_code: Codes | None = None,
    cmd_code: TextCodes | None = None,
    flow_code: TextCodes | None = None,
    customs_code: TextCodes | None = None,
    mot_code: TextCodes | None = None,
    include_desc: bool | None = None,
    max_records: int | None = None,
) -> Result[list[TradeDataTarifflineRecord]]:
    """Fetch UN Comtrade's tariff lines with the key, up to 12 periods and 100,000 records.

    Upstream's ``getTariffline``: the records of a product code as the reporter files them,
    the rows that ``get_tariffline_data_preview`` gives one period and product at a time.
    Switzerland's 2023 imports of ``"090111"`` from Brazil came as 47 rows, about twelve for
    each of four modes of transport. One call, one of the key's daily quota. No count comes
    first: ``countOnly`` counted 10 records for a query of 47 rows, so no query above 100,000
    records is refused before the call, and an answer of 100,000 rows may be cut, as upstream
    cut ``get_data``'s without a word: a note says so, and ``meta.total`` stays ``None``.
    Arguments are checked before the call: an unknown code raises ``UnknownCode``, ``"H6"``,
    13 periods or a month with ``freq_code`` ``"A"`` ``InvalidRequestError``.

    Args:
        type_code: ``"C"`` goods, the one value the spec lists here.
        freq_code: ``"A"`` annual or ``"M"`` monthly.
        cl_code: Product classification, as ``list_codes("clCode")`` lists it: ``"HS"``,
            whose rows carry the edition the reporter used, ``classification_code`` ``"H6"``
            for Switzerland 2023. ``"H6"`` is refused before the call, since upstream
            answered it with HTTP 500 for Switzerland's 2023, which reported in it.
        reporter_code: Reporters, one or a list, as ``list_reporters`` lists them, e.g.
            ``"757"`` Switzerland.
        period: Years ``"2023"`` or months ``"202305"``, one or a list of at most 12, one
            call's; no answer to a 13th is recorded here. A month with ``freq_code`` ``"A"``
            or a year with ``"M"`` is refused before the call.
        partner_code: Partners, one or a list, as ``list_partners`` lists them, e.g.
            ``"76"`` Brazil.
        partner2_code: Second partners, one or a list, codes of ``list_partners``; a row
            without one carries ``-1``.
        cmd_code: Product codes of ``cl_code``, one or a list, e.g. ``"090111"``, or a
            wildcard such as ``"0901*"``. Checked by shape alone, not against the
            classification file: a tariff line's code has the digits of its reporter's
            dataset, ``length_cmd_code`` of ``get_tariffline_availability``.
        flow_code: Trade flows, one or a list: ``"X"`` exports, ``"M"`` imports.
        customs_code: Customs procedures, one or a list, e.g. ``"C01"`` clearance for home
            use.
        mot_code: Modes of transport, one or a list, e.g. ``"1000"`` air, ``"3200"`` road.
        include_desc: Upstream's ``includeDesc``: fills ``reporter_desc`` and
            ``reporter_iso``, the partner and second partner ones, ``flow_desc``,
            ``customs_desc``, ``mot_desc`` and the quantity unit abbreviations;
            ``cmd_desc`` stayed ``None``. Without it they are ``None``.
        max_records: At most this many rows, 1 to 100,000, upstream's ``maxRecords``: ``5``
            answered 5 of the 47 rows. No count says whether the query holds more, so an
            answer of ``max_records`` rows carries a note that it may.
    """
    request = validate_tariffline(
        type_code,
        freq_code,
        cl_code,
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
    )
    answer = await api.get_tariffline(**joined(request))
    rows = answer.payload.data
    more = _may_hold_more(len(rows), max_records)
    meta = ResultMeta(
        source=SOURCE,
        endpoint=GET_TARIFFLINE,
        request=request,
        retrieved_at=answer.retrieved_at,
        notes=[more] if more else [],
    )
    return Result(data=rows, meta=meta)


@names_codes(freq_code=FREQ_CODES, reporter_code=REPORTERS)
async def get_tariffline_availability_async(
    type_code: str,
    freq_code: str,
    cl_code: str,
    *,
    reporter_code: Codes | None = None,
    period: Codes | None = None,
    published_date_from: str | None = None,
    published_date_to: str | None = None,
) -> Result[list[DataAvailabilityTariffline]]:
    """List UN Comtrade's tariff-line datasets a query covers, with release dates.

    Upstream's ``getDaTariffline``, the keyed twin of
    ``get_tariffline_availability_preview``: per reporter and period, the dataset of its
    tariff lines, how many records it holds, the digits of its product codes
    (``length_cmd_code``) and when it was first and last released, naive as upstream prints
    them. One call, one of the key's daily quota. A period nobody reported returns an empty
    list. Arguments are checked before the call; an unknown reporter code raises
    ``UnknownCode``, another mistake ``InvalidRequestError``.

    Args:
        type_code: ``"C"`` goods or ``"S"`` services.
        freq_code: ``"A"`` annual or ``"M"`` monthly.
        cl_code: Classification, as ``list_codes("clCode")`` lists it: ``"HS"`` for the
            tariff lines as reported (Switzerland 2023 is an ``"H6"`` dataset of 2,955,451).
        reporter_code: Reporters, one or a list, as ``list_reporters`` lists them, e.g.
            ``"757"`` Switzerland. Omit for every reporter.
        period: Years ``"2023"`` or months ``"202305"``, one or a list. A month with
            ``freq_code`` ``"A"`` or a year with ``"M"`` is refused before the call.
        published_date_from: Upstream's ``publishedDateFrom``, a day ``"2024-01-01"``:
            datasets released from then on. Switzerland's from ``"2024-01-01"`` to
            ``"2024-12-31"`` came as one dataset, its 2023.
        published_date_to: Upstream's ``publishedDateTo``, a day ``"2024-12-31"``.
    """
    request = validate_datasets(
        type_code,
        freq_code,
        cl_code,
        reporter_code=reporter_code,
        period=period,
        published_date_from=published_date_from,
        published_date_to=published_date_to,
    )
    answer = await api.get_da_tariffline(**joined(request))
    meta = ResultMeta(
        source=SOURCE,
        endpoint=GET_DA_TARIFFLINE,
        request=request,
        retrieved_at=answer.retrieved_at,
    )
    return Result(data=answer.payload.data, meta=meta)


@names_codes(freq_code=FREQ_CODES, flow_code=FLOW_CODES, qty_unit_code=QTY_UNIT_CODES)
async def get_suv_async(
    type_code: str,
    freq_code: str,
    cl_code: str,
    *,
    period: Codes | None = None,
    cmd_code: TextCodes | None = None,
    flow_code: TextCodes | None = None,
    qty_unit_code: str | None = None,
) -> Result[list[SuvRecord]]:
    """Fetch the standard unit values of products, each with its range, for a year.

    Upstream's ``getSUV``: one row per product code, trade flow, year and quantity unit, the
    unit value ``suv`` between ``uv_min`` and ``uv_max``, per one ``qty_unit_abbr``; no
    reporter, and no currency, which upstream does not name. Years, imports and exports only:
    a month and ``"RX"``, re-exports, answered no row, so a month and every other flow are
    refused before the call. One call sends at most 2 requests, 8 attempts with retries: the
    classification file of a product code, without the key and once per process, then the
    keyed call. ``meta.total`` stays ``None``, and an answer of 100,000 rows carries a note
    that the query may hold more. An unknown code raises ``UnknownCode``, another mistake
    ``InvalidRequestError``.

    Args:
        type_code: ``"C"`` goods or ``"S"`` services; goods alone are recorded here.
        freq_code: ``"A"`` annual. Upstream lists ``"M"`` too, but any ``period`` is refused
            with it: a month answered no row, and a year implies ``"A"``, though no recording
            shows what upstream answers to a year with ``"M"``.
        cl_code: Product classification, as ``list_codes("clCode")`` lists it: ``"HS"``, the
            one recorded here, whose rows carry ``classification_code`` ``"HS"``.
        period: Years, one or a list of at most 12, one call's: ``"2022"``,
            ``["2021", "2022"]``; no answer to a 13th is recorded here. A month such as
            ``"202206"`` is refused before the call.
        cmd_code: Product codes of ``cl_code``, one or a list, as
            ``list_commodities(cl_code)`` lists them: ``"090111"`` coffee,
            ``["010121", "090111"]``. A code that the classification file of ``cl_code``
            lacks, or a wildcard that begins none of its codes, raises
            ``InvalidRequestError`` with the closest codes before the keyed call. ``"BE"``
            and ``"TM"`` have no file, so their codes are checked by shape alone. No answer to
            a wildcard, ``"TOTAL"`` or ``"AG2"`` is recorded here.
        flow_code: ``"M"`` imports or ``"X"`` exports, one or a list, in either case. Omit for
            both.
        qty_unit_code: One quantity unit, as ``list_codes("qtyUnitCode")`` lists it: ``"8"``
            kilograms, ``"5"`` number of items. Omit for every unit of a product: purebred
            horses, ``"010121"``, came in both, coffee in kilograms alone.
    """
    request = validate_suv(
        type_code,
        freq_code,
        cl_code,
        period=period,
        cmd_code=cmd_code,
        flow_code=flow_code,
        qty_unit_code=qty_unit_code,
    )
    await _check_cmd_codes(cl_code, cmd_code)
    answer = await api.get_suv(**joined(request))
    rows = answer.payload.data
    more = _may_hold_more(len(rows), None)
    meta = ResultMeta(
        source=SOURCE,
        endpoint=GET_SUV,
        request=request,
        retrieved_at=answer.retrieved_at,
        notes=[more] if more else [],
    )
    return Result(data=rows, meta=meta)


@names_codes(
    freq_code=FREQ_CODES,
    reporter_code=REPORTERS,
    partner_code=PARTNERS,
    flow_code=FLOW_CODES,
)
async def get_trade_matrix_async(
    type_code: str,
    freq_code: str,
    cl_code: str,
    *,
    reporter_code: Codes | None = None,
    period: Codes | None = None,
    partner_code: Codes | None = None,
    cmd_code: TextCodes | None = None,
    flow_code: TextCodes | None = None,
    aggregate_by: TextCodes | None = None,
    include_desc: bool | None = None,
) -> Result[list[TradeDataRecord]]:
    """Fetch UN Comtrade's trade matrix, a year's trade in the classification ``"TM"``.

    Upstream's ``getTradeMatrix``: rows by reporter, year, partner, product code and flow, as
    recorded with ``primary_value`` alone, no quantity, weight, CIF or FOB value.
    ``get_data`` with ``cl_code`` ``"TM"`` reads the same rows, each field alike in the one
    query recorded on both operations, Switzerland's 2023 exports to the World, and sends two
    keyed requests, a count and the data. This sends one keyed request, at most 4 attempts:
    ``meta.total`` stays ``None``, and an answer of 100,000 rows carries a note that the query
    may hold more; ``count_data`` counts one first. Another frequency, classification or flow
    than listed below is refused before the call. An unknown area code raises ``UnknownCode``,
    another mistake ``InvalidRequestError``.

    Args:
        type_code: ``"C"`` goods or ``"S"`` services; goods alone are recorded here.
        freq_code: ``"A"`` annual, the one that upstream lists; no answer to ``"M"`` is
            recorded here.
        cl_code: ``"TM"``, the trade matrix, the one that upstream lists. Upstream answered
            ``"HS"`` here too, with the rows that ``get_data`` answers in ``"HS"``: ask it for
            another classification.
        reporter_code: Reporting areas as UN Comtrade's numeric codes, one or a list, as
            ``list_reporters`` lists them: ``"757"`` Switzerland, ``842`` USA, ``[757, 842]``.
            Omit for every reporter.
        period: Years, one or a list of at most 12, one call's: ``"2023"``,
            ``["2022", "2023"]``. A month such as ``"202306"`` is refused before the call,
            since upstream words ``period`` as a year here; no answer to a month or to a 13th
            year is recorded.
        partner_code: Partner areas, one or a list, as ``list_partners`` lists them: ``"0"``
            World (the total over all partners), ``"276"`` Germany. Omit for every partner.
        cmd_code: Product codes of SITC Rev. 3, the ``"S3"`` that upstream names here, one or a
            list, as ``list_commodities("S3")`` lists them: ``"TOTAL"`` for all goods, ``"0"``
            to ``"9"`` the one-digit codes, whose recorded values add up to ``"TOTAL"``.
            Checked by shape alone, since upstream serves no classification file for ``"TM"``;
            no answer to a longer code, a wildcard or ``"AG1"`` is recorded here.
        flow_code: ``"X"`` exports or ``"M"`` imports, the two that upstream lists here, one
            or a list, in either case. Omit for both. No answer to another flow is recorded.
        aggregate_by: Upstream parameters to aggregate the results over, one or a list
            from ``cmdCode``, ``period``, ``partnerCode``, ``partner2Code``,
            ``reporterCode``, ``customsCode``, ``motCode``, as in ``get_data``; no answer to
            one is recorded here.
        include_desc: Upstream's ``includeDesc``, "Include descriptions of data variables",
            sent on as given; without it the ``*_iso`` and ``*_desc`` fields are ``None``.
    """
    request = validate_trade_matrix(
        type_code,
        freq_code,
        cl_code,
        reporter_code=reporter_code,
        period=period,
        partner_code=partner_code,
        cmd_code=cmd_code,
        flow_code=flow_code,
        aggregate_by=aggregate_by,
        include_desc=include_desc,
    )
    answer = await api.get_trade_matrix(**joined(request))
    rows = answer.payload.data
    more = _may_hold_more(len(rows), None, uncounted=f"its {GET_TRADE_MATRIX} documents no count")
    meta = ResultMeta(
        source=SOURCE,
        endpoint=GET_TRADE_MATRIX,
        request=request,
        retrieved_at=answer.retrieved_at,
        notes=[more] if more else [],
    )
    return Result(data=rows, meta=meta)


async def get_mbs_async(
    *,
    series_type: str,
    year: Codes | None = None,
    country_code: Codes | None = None,
    period: Codes | None = None,
    period_type: str | None = None,
    table_type: str | None = None,
) -> Result[list[MbsRecord]]:
    """Fetch UN Comtrade's MBS series: a country's total trade or its conversion factors.

    Upstream's ``getMBS``, "historical time series" of two tables of the Monthly Bulletin of
    Statistics, from 1946: ``T35``, total trade, and ``T38``, conversion factors. One row per
    country, trade flow and period, its ``value`` as sent, with ``currency_type`` ``"$"`` and
    ``value_unit`` ``"M"`` on ``T35``, which upstream does not explain. ``get_mbs_preview``
    answered the same rows without the key. One keyed request, at most 4 attempts, and no
    count: ``meta.total`` stays ``None``, and an answer of 100,000 rows carries a note that the
    query may hold more, so name countries and years. Each argument is checked before the call
    by what upstream's document lists or words, and a problem raises ``InvalidRequestError``.

    Args:
        series_type: One series, by table, frequency, measurement and currency:
            ``"T35.A.V.$"`` annual, ``"T35.Q.V.$"`` quarterly or ``"T35.M.V.$"`` monthly total
            trade, ``"T38.A.CF."``, ``"T38.Q.CF."`` or ``"T38.M.CF."`` conversion factors.
            Required: upstream answered a query without it with HTTP 404. With the key the two
            annual series are recorded here, and no answer to a quarterly or a monthly one.
        year: Years, one or a list, ``"2022"``, ``["2021", "2022"]``. Omit for any year. Upstream
            names no limit, and no answer to more than one is recorded here.
        country_code: Countries by their number, one or a list: ``"842"`` United States,
            ``["842", "392"]`` with Japan. Upstream lists no country of the MBS, so any number is
            sent, and no answer to one that the MBS does not have is recorded here.
        period: Months ``"202206"`` or years ``"2022"``, one or a list. No answer to it is
            recorded here with the key; ``get_mbs_preview`` answered June 2022 in
            ``"T35.M.V.$"``. Ask for an annual row by ``year``: its own ``period``,
            ``"202252"``, is no month and is refused before the call.
        period_type: ``"A"`` annual, ``"Q"`` quarterly or ``"M"`` monthly, which ``series_type``
            names too: no answer to any of them beside a ``series_type`` is recorded here.
        table_type: ``"T35"`` or ``"T38"``, which ``series_type`` names too: no answer to it is
            recorded here.
    """
    request = validate_mbs(
        series_type=series_type,
        year=year,
        country_code=country_code,
        period=period,
        period_type=period_type,
        table_type=table_type,
        keyed=True,
    )
    answer = await api.get_mbs(**joined(request))
    rows = answer.payload.data
    more = _may_hold_more(len(rows), None)
    meta = ResultMeta(
        source=SOURCE,
        endpoint=GET_MBS,
        request=request,
        retrieved_at=answer.retrieved_at,
        notes=[more] if more else [],
    )
    return Result(data=rows, meta=meta)


@names_codes(freq_code=FREQ_CODES, reporter_code=REPORTERS)
async def get_metadata_async(
    type_code: str,
    freq_code: str,
    cl_code: str,
    *,
    reporter_code: Codes | None = None,
    period: Codes | None = None,
) -> Result[list[MetadataDataset]]:
    """List UN Comtrade's publication notes for a reporter's datasets, one per publication.

    Upstream's ``getMetadata``: per dataset (reporter and period), a note for its first
    publication ("New Data") and one for each revision ("Revised Data"), each with its
    ``publication_date`` and what the reporter's data rests on: ``currency``, the import
    and export conversion factors (``Decimal``), ``trade_system`` (``"General"`` or
    ``"Special"``), the valuation (``"CIF"``, ``"FOB"``) and partner attribution. One call.
    ``reporter_code`` and ``period`` are not in upstream's spec, but upstream honours them
    as the official ``comtradeapicall`` package sends them; without ``reporter_code`` the
    answer holds every reporter's notes, so name one.

    Args:
        type_code: ``"C"`` goods or ``"S"`` services.
        freq_code: ``"A"`` annual or ``"M"`` monthly.
        cl_code: Classification: ``"HS"`` (``"H6"`` is answered the same), SITC
            ``"SS"`` or ``"S1"`` to ``"S4"``, ``"BE"``, ``"TM"``, for services ``"EB"``,
            ``"EB02"``, ``"EB10"``.
        reporter_code: Reporters, one or a list, as ``list_reporters`` lists them:
            ``"757"`` Switzerland (38 annual datasets, 1988 onwards), ``"842"`` USA,
            ``"276"`` Germany, ``"156"`` China.
        period: Years ``"2023"`` or months ``"202305"``, one or a list. Omit for every
            period. A month with ``freq_code`` ``"A"`` or a year with ``"M"`` is refused
            before the call, since upstream answers either with no dataset.
    """
    request = validate_datasets(
        type_code, freq_code, cl_code, reporter_code=reporter_code, period=period
    )
    answer = await api.get_metadata(**joined(request))
    meta = ResultMeta(
        source=SOURCE, endpoint=GET_METADATA, request=request, retrieved_at=answer.retrieved_at
    )
    return Result(data=answer.payload.data, meta=meta)


async def get_live_update_async() -> Result[list[LiveUpdateRecord]]:
    """List the 50 most recent releases in UN Comtrade's release pipeline, newest first.

    Upstream's ``getLiveUpdate``: for each release the reporter (``reporter_code``, a
    string here, e.g. ``"842"``), ``type_code``, ``freq_code``, ``classification_code``,
    ``period``, file ``size``, ``status`` and ``release_status`` (e.g. ``"Released"``),
    and four times: ``started_at`` and ``completed_at`` (UTC), ``last_updated`` (a day)
    and ``queued_at`` (no zone given, kept naive). There is no publication date field;
    ``get_data_availability`` and ``get_metadata`` carry those per dataset. One call, no
    arguments. Upstream's ``count`` (174 when recorded) is not the number of rows, so it
    is not returned.
    """
    answer = await api.get_live_update()
    meta = ResultMeta(source=SOURCE, endpoint=GET_LIVE_UPDATE, retrieved_at=answer.retrieved_at)
    return Result(data=answer.payload.data, meta=meta)


@names_codes(
    freq_code=FREQ_CODES,
    reporter_code=REPORTERS,
    partner_code=PARTNERS,
    partner2_code=PARTNERS,
    customs_code=CUSTOMS_CODES,
    mot_code=MOT_CODES,
)
async def get_trade_balance_async(
    type_code: str,
    freq_code: str,
    cl_code: str,
    *,
    reporter_code: Codes | None = None,
    period: Codes | None = None,
    partner_code: Codes | None = None,
    partner2_code: Codes | None = None,
    cmd_code: TextCodes | None = None,
    customs_code: TextCodes | None = None,
    mot_code: TextCodes | None = None,
    aggregate_by: TextCodes | None = None,
    breakdown_mode: str | None = None,
    include_desc: bool | None = None,
) -> Result[list[TradeBalanceRecord]]:
    """Fetch UN Comtrade trade data with a reporter's exports and imports side by side.

    Upstream's ``getTradeBalance``, which its spec marks "EXPERIMENTAL - USE SPARINGLY".
    One call sends at most 2 requests, 8 attempts with retries: the classification file of
    a product code, without the key and once per process, then the keyed call. Each row, a
    ``TradeBalanceRecord``, holds a reporter's exports (``*_x``) and imports (``*_m``) with
    one partner, second partner, product code, customs procedure, mode of transport and
    period, and ``primary_value_bal``, which the spec defines as "X - M". A query nothing
    matches returns an empty list. ``meta.total`` is upstream's ``count``. The query must
    name ``reporter_code`` or ``partner_code``, and ``cmd_code``, since upstream offers no
    count to check a query's size first. Arguments are checked before the keyed call: an
    unknown area, customs or transport code raises ``UnknownCode``, another mistake
    ``InvalidRequestError``.

    Args:
        type_code: ``"C"`` goods or ``"S"`` services.
        freq_code: ``"A"`` annual or ``"M"`` monthly.
        cl_code: Product classification, checked against the package's list: ``"HS"``
            (all HS editions as reported, the one recorded here; rows name the edition in
            ``classification_code``, e.g. ``"H6"``), an edition ``"H0"`` to ``"H6"``,
            SITC ``"SS"``, ``"S1"`` to ``"S4"``, BEC ``"B4"``, ``"B5"``, ``"BE"``,
            ``"TM"``, for services EBOPS ``"EB"``, ``"EB02"``, ``"EB10"``, ``"EB10S"``.
            The Tools spec lists ``HS``, ``S1`` to ``S4``, ``BE4``, ``BE5``, ``EB``,
            ``EB02``, ``EB10`` and ``EBSDMX``; ``BE4``, ``BE5`` and ``EBSDMX`` are not in
            the package's list, and both Tools answered each with HTTP 400, "The field
            clCode is invalid", so they are refused before the call.
        reporter_code: Reporting areas as UN Comtrade's numeric codes, one or a list,
            e.g. ``"757"`` Switzerland, ``842`` USA, ``"276"`` Germany, ``"156"`` China,
            ``[757, 842]``, as ``list_reporters`` lists them. Some differ from ISO numeric
            codes: Switzerland is 757, not 756. Required unless ``partner_code`` is given.
        period: Years ``"2023"`` (annual) or months ``"202305"`` (monthly), one or a list
            of at most 12, e.g. ``["2021", "2022", "2023"]``. A month with ``freq_code``
            ``"A"`` or a year with ``"M"`` is refused before the call, since upstream
            answers either with no row.
        partner_code: Partner areas, one or a list, as ``list_partners`` lists them:
            ``"0"`` World (the total over all partners), ``"276"`` Germany. Required
            unless ``reporter_code`` is given; omitted, upstream's default applies, which
            on ``get_data`` is every partner, one row each.
        partner2_code: Second partner (consignment) areas, one or a list, codes of
            ``list_partners``; ``"0"`` is the total.
        cmd_code: Product codes of ``cl_code``, one or a list, as
            ``list_commodities(cl_code)`` lists them: ``"TOTAL"`` for all goods,
            ``"AG2"`` for every chapter, codes such as ``"27"``, ``"0901"`` or
            ``"090111"``, wildcards such as ``"27??"``. A code that the classification
            file of ``cl_code`` lacks, or a wildcard that begins none of its codes, raises
            ``InvalidRequestError`` with the closest codes before the keyed call; the file
            is fetched once per process, without the key, and not for ``"TOTAL"`` or
            ``"AG1"`` to ``"AG6"``. ``"BE"`` and ``"TM"`` have no file, so their codes are
            checked by shape alone.
        customs_code: Customs procedures, one or a list: ``"C00"`` the total, ``"C01"``
            clearance for home use, ``"C03"`` outright exportation. Omit for every
            procedure, one row each.
        mot_code: Modes of transport, one or a list: ``"0"`` the total, ``"1000"`` air,
            ``"2100"`` sea, ``"3100"`` railway, ``"3200"`` road, ``"9100"`` pipelines and
            cables. Omit for every mode, one row each.
        aggregate_by: Upstream parameters to aggregate the results over, one or a list
            from ``cmdCode``, ``period``, ``partnerCode``, ``partner2Code``,
            ``reporterCode``, ``customsCode``, ``motCode``, e.g. ``"cmdCode"``; sent on as
            given. With ``cmd_code`` ``"AG2"`` and ``"cmdCode"`` upstream answered one row
            for each chapter, 96 for Switzerland's 2023, summing to the total, where
            ``get_data`` answers the aggregated parameters as ``-2``.
        breakdown_mode: Omitted, upstream's default: every customs procedure, mode of
            transport and second partner, one row each. ``"classic"``: the total row only
            (``customs_code`` ``"C00"``, ``mot_code`` 0, ``partner2_code`` 0). ``"plus"``,
            the spec's other value, answers the same rows as the default.
        include_desc: Upstream's ``includeDesc``, "Include descriptions of data
            variables": with it the recorded rows have ``reporter_iso``/``reporter_desc``,
            the partner and second partner ones, ``cmd_desc``, ``customs_desc``,
            ``mot_desc``, the quantity unit abbreviations, ``aggr_level`` and ``is_leaf``
            filled; without it the same rows and values come back with those fields
            ``None``.
    """
    request = validate_trade_balance(
        type_code,
        freq_code,
        cl_code,
        reporter_code=reporter_code,
        period=period,
        partner_code=partner_code,
        partner2_code=partner2_code,
        cmd_code=cmd_code,
        customs_code=customs_code,
        mot_code=mot_code,
        aggregate_by=aggregate_by,
        breakdown_mode=breakdown_mode,
        include_desc=include_desc,
    )
    await _check_cmd_codes(cl_code, cmd_code)
    answer = await api.get_trade_balance(**joined(request))
    meta = ResultMeta(
        source=SOURCE,
        endpoint=GET_TRADE_BALANCE,
        request=request,
        retrieved_at=answer.retrieved_at,
        total=answer.payload.count,
    )
    return Result(data=answer.payload.data, meta=meta)


@names_codes(
    freq_code=FREQ_CODES,
    reporter_code=REPORTERS,
    partner_code=PARTNERS,
    flow_code=FLOW_CODES,
)
async def get_bilateral_data_async(
    type_code: str,
    freq_code: str,
    cl_code: str,
    *,
    reporter_code: Codes | None = None,
    period: Codes | None = None,
    partner_code: Codes | None = None,
    cmd_code: TextCodes | None = None,
    flow_code: str | None = None,
    include_desc: bool | None = None,
) -> Result[BilateralData]:
    """Compare a reporter's trade figures with its partners' mirror figures, row by row.

    Upstream's ``getBilateralData``, "basic trade data joined with mirror partner data",
    which its spec marks "EXPERIMENTAL - USE SPARINGLY". One call sends at most 2 requests,
    8 attempts with retries: the classification file of a product code, without the key and
    once per process, then the keyed call. ``data`` is a ``BilateralData``: upstream's
    ``note``, which qualifies the mirror, its ``timestamp_requested`` and the rows,
    ``data.data``, each a ``BilateralDataRecord`` of one reporter, partner, product code,
    flow and period, the reporter's figures beside the mirror, for its exports its
    partners' imports. The Help Center warns that the mirror depends on other reporters'
    data, so a mirror of 0 is no evidence of no trade. ``meta.total`` is upstream's
    ``count``. The query must name ``reporter_code`` or ``partner_code``, and
    ``cmd_code``, since upstream offers no count to check a query's size first.

    Args:
        type_code: ``"C"`` goods or ``"S"`` services.
        freq_code: ``"A"`` annual or ``"M"`` monthly.
        cl_code: Product classification, checked against the package's list: ``"HS"``
            (all HS editions as reported, the one recorded here; rows name the edition in
            ``classification_code``, e.g. ``"H6"``), an edition ``"H0"`` to ``"H6"``,
            SITC ``"SS"``, ``"S1"`` to ``"S4"``, BEC ``"B4"``, ``"B5"``, ``"BE"``,
            ``"TM"``, for services EBOPS ``"EB"``, ``"EB02"``, ``"EB10"``, ``"EB10S"``.
            The Tools spec lists ``HS``, ``S1`` to ``S4``, ``BE4``, ``BE5``, ``EB``,
            ``EB02``, ``EB10`` and ``EBSDMX``; ``BE4``, ``BE5`` and ``EBSDMX`` are not in
            the package's list, and both Tools answered each with HTTP 400, "The field
            clCode is invalid", so they are refused before the call.
        reporter_code: Reporting areas as UN Comtrade's numeric codes, one or a list,
            e.g. ``"757"`` Switzerland, ``842`` USA, ``"276"`` Germany, ``"156"`` China,
            ``[757, 842]``, as ``list_reporters`` lists them. Some differ from ISO numeric
            codes: Switzerland is 757, not 756. Required unless ``partner_code`` is given.
        period: Years ``"2023"`` (annual) or months ``"202305"`` (monthly), one or a
            list, e.g. ``["2021", "2022", "2023"]``; unlike ``get_data``, more than 12
            are accepted (13 answered 13 rows). A month with ``freq_code`` ``"A"`` or a
            year with ``"M"`` is refused before the call, since upstream answers either
            with no row and a note that the periods are outside its coverage.
        partner_code: Partner areas, one or a list, as ``list_partners`` lists them:
            ``"842"`` USA, ``"276"`` Germany, ``[842, 276]``, one row each. Required
            unless ``reporter_code`` is given.
        cmd_code: Product codes of ``cl_code``, one or a list, as
            ``list_commodities(cl_code)`` lists them: ``"TOTAL"`` for all goods,
            ``"AG2"`` for every chapter, codes such as ``"27"``, ``"0901"`` or
            ``"090111"``, wildcards such as ``"27??"``. A code that the classification
            file of ``cl_code`` lacks, or a wildcard that begins none of its codes, raises
            ``InvalidRequestError`` with the closest codes before the keyed call; the file
            is fetched once per process, without the key, and not for ``"TOTAL"`` or
            ``"AG1"`` to ``"AG6"``. ``"BE"`` and ``"TM"`` have no file, so their codes are
            checked by shape alone.
        flow_code: One trade flow, never a list: ``"X"`` exports or ``"M"`` imports,
            each answered with its mirror; upstream refuses both in one call (``"M,X"``),
            so call once per flow.
        include_desc: Upstream's ``includeDesc``, sent on as given: the recorded answers
            carry no descriptions with or without it (the ``*_iso`` and ``*_desc`` fields
            stay ``None``); ``list_reporters`` and ``list_partners`` name the codes.
    """
    request = validate_bilateral_data(
        type_code,
        freq_code,
        cl_code,
        reporter_code=reporter_code,
        period=period,
        partner_code=partner_code,
        cmd_code=cmd_code,
        flow_code=flow_code,
        include_desc=include_desc,
    )
    await _check_cmd_codes(cl_code, cmd_code)
    answer = await api.get_bilateral_data(**joined(request))
    meta = ResultMeta(
        source=SOURCE,
        endpoint=GET_BILATERAL_DATA,
        request=request,
        retrieved_at=answer.retrieved_at,
        total=answer.payload.count,
    )
    return Result(data=BilateralData.project(answer.payload), meta=meta)


async def get_comtrade_releases_async() -> Result[list[ComtradeRelease]]:
    """List UN Comtrade's recent data releases: which reporter's dataset came out when.

    Upstream's public ``getComtradeReleases``, "the list of the recent releases, the same
    with the UI live update page"
    (https://comtrade.un.org/en/data-availability/recent-releases). Keyless: no key is sent
    and no daily quota is spent, so the call goes out once the key's daily quota is spent
    too, at the client's pace. One row per release: ``reporter_code`` (UN
    Comtrade's code, e.g. 757 Switzerland), ``dataset_desc`` (e.g. ``"Switzerland CM
    202601"``), ``flag_code`` and ``nr``, whose meanings upstream does not state, and
    ``date_release``, a naive datetime: upstream prints it without a UTC offset and states
    no zone. UN Comtrade keeps one version of each dataset, so a revised release replaces
    the earlier data. ``meta.total`` is upstream's count. No arguments, one call;
    ``get_data_availability`` gives a dataset's first and latest release.
    """
    answer = await api.get_comtrade_releases()
    meta = ResultMeta(
        source=SOURCE,
        endpoint=GET_COMTRADE_RELEASES,
        retrieved_at=answer.retrieved_at,
        total=answer.payload.count,
    )
    return Result(data=answer.payload.data, meta=meta)


@names_codes(freq_code=FREQ_CODES, reporter_code=REPORTERS)
async def get_world_share_async(
    type_code: str,
    freq_code: str,
    *,
    reporter_code: Codes | None = None,
    period: Codes | None = None,
) -> Result[list[WorldShare]]:
    """List each reporter's share of world trade per period, with its release dates.

    Upstream's public ``getWorldShare``, "Get the World Share (including estimates)". The
    spec states neither whether ``world_share`` is a fraction or a percentage nor of which
    trade. A row with ``is_available`` false still carries a ``world_share``, but
    ``first_released`` and ``last_released`` read ``0001-01-01T00:00:00``, upstream's
    placeholder on unavailable datasets, kept as sent; upstream states no meaning for
    ``is_available`` or ``data_count``. The four times are naive, each beside its text as
    upstream prints it. Keyless: no key is sent and no daily quota is spent. One call, rows in
    upstream's order; a period nobody reported returns an empty list. The MCP tool returns up
    to 400 rows or 150 KB, so one period for every reporter reaches an agent whole. Arguments
    are checked before the call: an unknown reporter code raises ``UnknownCode``, another
    mistake ``InvalidRequestError``.

    Args:
        type_code: ``"C"`` goods or ``"S"`` services.
        freq_code: ``"A"`` annual or ``"M"`` monthly.
        reporter_code: Reporters, one or a list, as ``list_reporters`` lists them:
            ``"757"`` Switzerland, ``"842"`` USA, ``"156"`` China, ``[757, 842]``. Omit for
            every reporter (214 rows for 2023, annual goods).
        period: Years ``"2023"`` (annual) or months ``"202301"`` (monthly), one or a
            list, e.g. ``["2022", "2023"]``. ``"recent"``, which the spec lists, is refused
            before the call, since upstream answered it with HTTP 500 on every recorded try,
            with and without a reporter: name the periods. A month with ``freq_code``
            ``"A"`` or a year with ``"M"`` is refused before the call, since upstream
            answers either with no row. Omit for every period (64 annual rows for
            Switzerland, 1962 to 2025); omitted with ``reporter_code``, upstream answers
            every reporter and every period, 12,575 rows, about 5 MB, uncut.
    """
    request = validate_world_share(type_code, freq_code, reporter_code=reporter_code, period=period)
    answer = await api.get_world_share(**joined(request))
    meta = ResultMeta(
        source=SOURCE,
        endpoint=GET_WORLD_SHARE,
        request=request,
        retrieved_at=answer.retrieved_at,
        total=answer.payload.count,
    )
    return Result(data=answer.payload.data, meta=meta)


PREVIEW_CODES: Mapping[str, PackagedCodes] = {
    name: DATA_CODES[name] for name in ("freq_code", "reporter_code", "partner_code", "flow_code")
}
"""The code arguments of ``public/v1/preview`` that a packaged list names, for ``names_codes``."""


@names_codes(**PREVIEW_CODES)
async def get_data_preview_async(
    type_code: str,
    freq_code: str,
    cl_code: str,
    *,
    reporter_code: Codes | None = None,
    period: Codes | None = None,
    partner_code: Codes | None = None,
    cmd_code: TextCodes | None = None,
    flow_code: TextCodes | None = None,
) -> Result[list[TradeDataRecord]]:
    """Preview UN Comtrade's final trade data without a key: one period and one product.

    Upstream's public ``preview``, the keyless twin of ``get_data``: the rows of
    ``get_data``, for one period and one product code a call and at most 500 records (the
    Help Center's limits), no count first. Switzerland's 2023 exports to the World came as
    the total row alone, where ``get_data`` answers each customs procedure and mode of
    transport. Keyless: no key is sent and no daily quota is spent. One call. Arguments are
    checked before the call: a second period or product code is refused, an unknown code
    raises ``UnknownCode``, a month with ``freq_code`` ``"A"`` or a year with ``"M"``
    ``InvalidRequestError``. Product codes are checked by shape, not against their file.

    Args:
        type_code: ``"C"`` goods or ``"S"`` services.
        freq_code: ``"A"`` annual or ``"M"`` monthly.
        cl_code: Product classification, as ``list_codes("clCode")`` lists it, e.g. ``"HS"``.
        reporter_code: Reporters, one or a list, as ``list_reporters`` lists them, e.g.
            ``"757"`` Switzerland.
        period: One year ``"2023"`` or month ``"202305"``.
        partner_code: Partners, one or a list, as ``list_partners`` lists them: ``"0"``
            World.
        cmd_code: One product code of ``cl_code``, e.g. ``"TOTAL"`` or ``"0901"``.
        flow_code: Trade flows, one or a list: ``"X"`` exports, ``"M"`` imports.
    """
    request = validate_preview(
        type_code,
        freq_code,
        cl_code,
        reporter_code=reporter_code,
        period=period,
        partner_code=partner_code,
        cmd_code=cmd_code,
        flow_code=flow_code,
        keyed="get_data",
    )
    answer = await api.preview(**joined(request))
    meta = ResultMeta(
        source=SOURCE, endpoint=PREVIEW, request=request, retrieved_at=answer.retrieved_at
    )
    return Result(data=answer.payload.data, meta=meta)


@names_codes(**DATA_CODES)
async def get_tariffline_data_preview_async(
    type_code: str,
    freq_code: str,
    cl_code: str,
    *,
    reporter_code: Codes | None = None,
    period: Codes | None = None,
    partner_code: Codes | None = None,
    partner2_code: Codes | None = None,
    cmd_code: TextCodes | None = None,
    flow_code: TextCodes | None = None,
    customs_code: TextCodes | None = None,
    mot_code: TextCodes | None = None,
) -> Result[list[TradeDataTarifflineRecord]]:
    """Preview UN Comtrade's tariff lines without a key: one period and one product.

    Upstream's public ``previewTariffline``: the records of a product code as the reporter
    files them, for one period and one product code a call and at most 500 records (the
    Help Center's limits). Switzerland's 2023 imports of ``"090111"`` from Brazil came as
    the 47 rows the keyed operation answers, about twelve for each of four modes of
    transport, which no column but their quantities and values tells apart. Keyless: no key
    is sent and no daily quota is
    spent. One call. Arguments are checked before the call: a second period or product code
    is refused, an unknown code raises ``UnknownCode``, a month with ``freq_code`` ``"A"``
    or a year with ``"M"`` ``InvalidRequestError``.

    Args:
        type_code: ``"C"`` goods.
        freq_code: ``"A"`` annual or ``"M"`` monthly.
        cl_code: ``"HS"`` or an HS edition, the classifications the spec lists here.
        reporter_code: Reporters, one or a list, as ``list_reporters`` lists them, e.g.
            ``"757"`` Switzerland.
        period: One year ``"2023"`` or month ``"202305"``.
        partner_code: Partners, one or a list, as ``list_partners`` lists them, e.g.
            ``"76"`` Brazil.
        partner2_code: Second partners, one or a list, codes of ``list_partners``.
        cmd_code: One product code of ``cl_code``, e.g. ``"090111"``.
        flow_code: Trade flows, one or a list: ``"X"`` exports, ``"M"`` imports.
        customs_code: Customs procedures, one or a list, e.g. ``"C01"``.
        mot_code: Modes of transport, one or a list, e.g. ``"1000"`` air.
    """
    request = validate_preview(
        type_code,
        freq_code,
        cl_code,
        reporter_code=reporter_code,
        period=period,
        partner_code=partner_code,
        partner2_code=partner2_code,
        cmd_code=cmd_code,
        flow_code=flow_code,
        customs_code=customs_code,
        mot_code=mot_code,
        keyed="get_tariffline_data",
    )
    answer = await api.preview_tariffline(**joined(request))
    meta = ResultMeta(
        source=SOURCE,
        endpoint=PREVIEW_TARIFFLINE,
        request=request,
        retrieved_at=answer.retrieved_at,
    )
    return Result(data=answer.payload.data, meta=meta)


@names_codes(freq_code=FREQ_CODES, reporter_code=REPORTERS)
async def get_metadata_preview_async(
    type_code: str,
    freq_code: str,
    cl_code: str,
    *,
    reporter_code: Codes | None = None,
    period: Codes | None = None,
) -> Result[list[MetadataDataset]]:
    """List UN Comtrade's publication notes of datasets without a key.

    Upstream's public ``getMetadata``, the keyless twin of ``get_metadata``: it answered
    Switzerland's 2023 with the notes ``get_metadata`` answers, honouring ``reporter_code``
    and ``period``, which its spec does not list. Without either it answers every reporter's
    every dataset, 5,490 for annual HS goods, about 5 MB, so name a reporter. Keyless: no key
    is sent and no daily quota is spent. One call; an unknown reporter code raises
    ``UnknownCode`` before it.

    Args:
        type_code: ``"C"`` goods or ``"S"`` services.
        freq_code: ``"A"`` annual or ``"M"`` monthly.
        cl_code: Classification, as ``list_codes("clCode")`` lists it, e.g. ``"HS"``.
        reporter_code: Reporters, one or a list, as ``list_reporters`` lists them, e.g.
            ``"757"`` Switzerland.
        period: Years ``"2023"`` or months ``"202305"``, one or a list. A month with
            ``freq_code`` ``"A"`` or a year with ``"M"`` is refused before the call.
    """
    request = validate_datasets(
        type_code, freq_code, cl_code, reporter_code=reporter_code, period=period
    )
    answer = await api.public.get_metadata(**joined(request))
    meta = ResultMeta(
        source=SOURCE,
        endpoint=api.public.GET_METADATA,
        request=request,
        retrieved_at=answer.retrieved_at,
    )
    return Result(data=answer.payload.data, meta=meta)


@names_codes(freq_code=FREQ_CODES, reporter_code=REPORTERS)
async def get_data_availability_preview_async(
    type_code: str,
    freq_code: str,
    cl_code: str,
    *,
    reporter_code: Codes | None = None,
    period: Codes | None = None,
) -> Result[list[DataAvailability]]:
    """List the UN Comtrade datasets a query covers, with release dates, without a key.

    Upstream's public ``getDA``, the keyless twin of ``get_data_availability``: it answered
    Switzerland's 2023 with the dataset ``get_data_availability`` answers, honouring
    ``reporter_code`` and ``period``, which its spec does not list; it takes no publication
    dates. Keyless: no key is sent and no daily quota is spent. One call; an unknown reporter
    code raises ``UnknownCode`` before it.

    Args:
        type_code: ``"C"`` goods or ``"S"`` services.
        freq_code: ``"A"`` annual or ``"M"`` monthly.
        cl_code: Classification, as ``list_codes("clCode")`` lists it, e.g. ``"HS"``.
        reporter_code: Reporters, one or a list, as ``list_reporters`` lists them, e.g.
            ``"757"`` Switzerland.
        period: Years ``"2023"`` or months ``"202305"``, one or a list. A month with
            ``freq_code`` ``"A"`` or a year with ``"M"`` is refused before the call.
    """
    request = validate_datasets(
        type_code, freq_code, cl_code, reporter_code=reporter_code, period=period
    )
    answer = await api.public.get_da(**joined(request))
    meta = ResultMeta(
        source=SOURCE, endpoint=api.public.GET_DA, request=request, retrieved_at=answer.retrieved_at
    )
    return Result(data=answer.payload.data, meta=meta)


@names_codes(freq_code=FREQ_CODES, reporter_code=REPORTERS)
async def get_tariffline_availability_preview_async(
    type_code: str,
    freq_code: str,
    cl_code: str,
    *,
    reporter_code: Codes | None = None,
    period: Codes | None = None,
) -> Result[list[DataAvailabilityTariffline]]:
    """List UN Comtrade's tariff-line datasets a query covers, with release dates, without a key.

    Upstream's public ``getDATariffline``: per reporter and period, the dataset of its tariff
    lines, how many it holds, the digits of its product codes (``length_cmd_code``) and when
    it was first and last released, naive as upstream prints them. It answered Switzerland's
    2023 as the keyed ``getDaTariffline`` does, honouring ``reporter_code`` and ``period``,
    which its spec does not list. Keyless: no key is sent and no daily quota is spent. One
    call; an unknown reporter code raises ``UnknownCode`` before it.

    Args:
        type_code: ``"C"`` goods or ``"S"`` services.
        freq_code: ``"A"`` annual or ``"M"`` monthly.
        cl_code: Classification, as ``list_codes("clCode")`` lists it, e.g. ``"HS"``.
        reporter_code: Reporters, one or a list, as ``list_reporters`` lists them, e.g.
            ``"757"`` Switzerland.
        period: Years ``"2023"`` or months ``"202305"``, one or a list. A month with
            ``freq_code`` ``"A"`` or a year with ``"M"`` is refused before the call.
    """
    request = validate_datasets(
        type_code, freq_code, cl_code, reporter_code=reporter_code, period=period
    )
    answer = await api.public.get_da_tariffline(**joined(request))
    meta = ResultMeta(
        source=SOURCE,
        endpoint=api.public.GET_DA_TARIFFLINE,
        request=request,
        retrieved_at=answer.retrieved_at,
    )
    return Result(data=answer.payload.data, meta=meta)


async def get_mbs_preview_async(
    *,
    series_type: str | None = None,
    year: Codes | None = None,
    country_code: Codes | None = None,
    period: Codes | None = None,
    period_type: str | None = None,
    table_type: str | None = None,
) -> Result[list[MbsRecord]]:
    """Fetch UN Comtrade's MBS series without a key: total trade or conversion factors.

    Upstream's public ``getMBS``, the keyless twin of ``get_mbs``: it answered the 2022 total
    trade of the United States and Japan with the rows that ``get_mbs`` answers, each field
    alike, and it takes a query without ``series_type``, which it answered with both tables.
    Keyless: no key is sent and no daily quota is spent. One request, at most 4 attempts, and no
    count: ``meta.total`` stays ``None``. How many records it serves is not known: the largest
    recorded answer holds 8, and no recording shows whether the 500 records that the Help Center
    gives a preview bind it, so name countries and years. Arguments are checked as those of
    ``get_mbs``, before the call.

    Args:
        series_type: One series, by table, frequency, measurement and currency:
            ``"T35.A.V.$"`` annual, ``"T35.Q.V.$"`` quarterly or ``"T35.M.V.$"`` monthly total
            trade, ``"T38.A.CF."``, ``"T38.Q.CF."`` or ``"T38.M.CF."`` conversion factors. Omit
            for both tables. Without the key ``"T35.A.V.$"`` and ``"T35.M.V.$"`` are recorded
            here, and no answer to a quarterly series or to one of ``T38`` by its name.
        year: Years, one or a list, ``"2022"``, ``["2021", "2022"]``. Omit for any year. Upstream
            names no limit, and no answer to more than one is recorded here.
        country_code: Countries by their number, one or a list: ``"842"`` United States,
            ``["842", "392"]`` with Japan. Upstream lists no country of the MBS, so any number is
            sent, and no answer to one that the MBS does not have is recorded here.
        period: Months ``"202206"`` or years ``"2022"``, one or a list. June 2022 is recorded
            here without the key, in ``"T35.M.V.$"``, a year or a second month is not. Ask for an
            annual row by ``year``: its own ``period``, ``"202252"``, is no month and is refused
            before the call.
        period_type: ``"A"`` annual, recorded here without ``series_type``, ``"Q"`` quarterly or
            ``"M"`` monthly. No answer to ``"Q"`` or ``"M"`` is recorded here, nor to any of the
            three beside a ``series_type``.
        table_type: ``"T35"`` or ``"T38"``; no answer to it is recorded here.
    """
    request = validate_mbs(
        series_type=series_type,
        year=year,
        country_code=country_code,
        period=period,
        period_type=period_type,
        table_type=table_type,
        keyed=False,
    )
    answer = await api.public.get_mbs(**joined(request))
    meta = ResultMeta(
        source=SOURCE,
        endpoint=api.public.GET_MBS,
        request=request,
        retrieved_at=answer.retrieved_at,
    )
    return Result(data=answer.payload.data, meta=meta)


async def list_reporters_async(*, search: str | None = None) -> Result[list[Reporter]]:
    """List the reporters UN Comtrade has trade data from, with the codes reporter_code takes.

    Answered from upstream's ``Reporters.json`` as packaged with this version
    (``reference/Reporters.json``), without an upstream call; ``meta.retrieved_at`` is
    when the package fetched it, ``meta.vintage`` is ``None``. 256 rows when packaged,
    one per reporter code, current and historical (``entry_expired_date`` is set on codes
    no longer used, such as ``280`` Fed. Rep. of Germany until 1990 or ``810`` USSR).
    Codes are UN Comtrade's, not always ISO numeric: ``757`` Switzerland (not 756),
    ``842`` USA, ``276`` Germany, ``156`` China; ``97`` European Union and ``975`` ASEAN
    are groups (``is_group``). ``search`` finds a code without reading the whole list.

    Args:
        search: Keep the rows where this text occurs, ignoring case, in the code
            (``reporter_code``), the ISO alpha-3 code or the names (``text``,
            ``reporter_desc``, ``reporter_note``), e.g. ``"switz"``, ``"757"``, ``"CHE"``
            (757 Switzerland, and 690 Seychelles by its name), ``"germany"`` (276 Germany,
            278 and 280 until 1990). Omit for every row.
    """
    packaged = PackagedList.load(PACKAGE, "Reporters")
    rows = [
        row
        for row in packaged.parse(Reporter, source=SOURCE)
        if matches(
            search,
            row.reporter_code,
            row.reporter_code_iso_alpha3,
            row.text,
            row.reporter_desc,
            row.reporter_note,
        )
    ]
    return Result(data=rows, meta=packaged.meta(SOURCE, request={"search": search}))


async def list_partners_async(*, search: str | None = None) -> Result[list[PartnerArea]]:
    """List the partner areas UN Comtrade records trade with, for partner_code and partner2_code.

    Answered from upstream's ``partnerAreas.json`` as packaged with this version
    (``reference/partnerAreas.json``), without an upstream call; ``meta.retrieved_at`` is
    when the package fetched it, ``meta.vintage`` is ``None``. 310 rows when packaged:
    ``0`` World (the total over all partners), countries in the reporters' code space
    (``757`` Switzerland, ``842`` USA, ``276`` Germany, ``156`` China) and areas that only
    occur as partners, such as ``899`` "Areas, nes" or ``756`` Switzerland under its ISO
    code. ``search`` finds a code without reading the whole list.

    Args:
        search: Keep the rows where this text occurs, ignoring case, in the code
            (``partner_code``), the ISO alpha-3 code or the names (``text``,
            ``partner_desc``, ``partner_note``), e.g. ``"world"``, ``"W00"``, ``"USA"``
            (840 United States of America, 841, 842 USA), ``"nes"``. Omit for every row.
    """
    packaged = PackagedList.load(PACKAGE, "partnerAreas")
    rows = [
        row
        for row in packaged.parse(PartnerArea, source=SOURCE)
        if matches(
            search,
            row.partner_code,
            row.partner_code_iso_alpha3,
            row.text,
            row.partner_desc,
            row.partner_note,
        )
    ]
    return Result(data=rows, meta=packaged.meta(SOURCE, request={"search": search}))


async def list_commodities_async(
    cl_code: str, *, search: str | None = None
) -> Result[list[Commodity]]:
    """List the product codes of one UN Comtrade classification, the values cmd_code takes.

    Fetched live from upstream's public classification file ``<cl_code>.json`` (no key, no
    quota) and kept for the life of the process: ``meta.retrieved_at`` is when the file
    was fetched, the first call's time on a later one. The lists are large: ``"HS"`` has
    8,262 codes (about 2 MB), each HS edition 6,000 to 7,000, SITC ``"SS"`` 7,863, BEC
    ``"B5"`` 178, EBOPS ``"EB"`` 423, so ``search`` narrows them. Every row has ``id`` (the
    code), ``text`` and ``parent``; the goods files add ``is_leaf`` and ``aggr_level`` (0
    for ``TOTAL``, then 2, 4 and 6 digits for HS). ``meta.vintage`` stays ``None``: the
    files carry no release identifier.

    Args:
        cl_code: The classification, with a file upstream: ``"HS"`` (all HS editions
            combined), an edition ``"H0"`` (1992) to ``"H6"`` (2022), SITC ``"SS"``
            (combined) or ``"S1"`` to ``"S4"``, BEC ``"B4"`` or ``"B5"``, EBOPS ``"EB"``
            (combined), ``"EB02"``, ``"EB10"`` or ``"EB10S"``. ``"BE"`` and ``"TM"``,
            which ``get_data`` takes, have no file.
        search: Keep the rows where this text occurs, ignoring case, in the code (``id``,
            and ``cmd_code`` in ``SS``) or the description (``text``, and
            ``description_original`` in ``SS``), e.g. ``"coffee"``, ``"crude"``,
            ``"0901"``. HS texts start with the code (``"0901 - Coffee, ..."``). Omit for
            every row.
    """
    request = validate_classification_file(cl_code)
    fetched = await api.reference(f"{cl_code}.json", Commodity)
    rows = [
        row
        for row in fetched.payload
        if matches(search, row.id, row.cmd_code, row.text, row.description_original)
    ]
    meta = ResultMeta(
        source=SOURCE,
        endpoint=f"{REFERENCE}/{cl_code}.json",
        retrieved_at=fetched.retrieved_at,
        request={**request, "search": search},
    )
    return Result(data=rows, meta=meta)


async def list_codes_async(param: str) -> Result[list[CodeValue]]:
    """List the values one UN Comtrade parameter takes, each with upstream's words for it.

    Answered from the list packaged with this version (``reference/<param>.json``),
    without an upstream call; ``meta.endpoint`` is the reference file or the spec the list
    came from, ``meta.retrieved_at`` when the package fetched it, ``meta.vintage`` is
    ``None``. Each row holds the value under the parameter's name in snake_case
    (``flow_code``, ``qty_unit_code``) and upstream's words for it under upstream's names,
    as ``param`` says for each list; a value the package takes from the spec carries none.
    At most 41 rows (``qtyUnitCode``). The answer for ``freqCode`` names in ``meta.notes``
    the row of ``Frequency.json`` it leaves out, ``Q`` (Quarterly), which no task takes.

    Args:
        param: The parameter, as upstream names it: ``"flowCode"``, ``"customsCode"``,
            ``"motCode"``, ``"clCode"``, ``"typeCode"``, ``"freqCode"``,
            ``"breakdownMode"``, ``"aggregateBy"``, ``"qtyUnitCode"`` or ``"mosCode"``.
            The words are ``text`` from the reference files for ``flowCode``
            (``tradeRegimes.json``), ``freqCode`` (``Frequency.json``), ``customsCode``,
            ``motCode`` and ``mosCode``; ``qty_abbr`` and ``qty_description`` for
            ``qtyUnitCode``; ``variable`` and ``description`` from
            ``ListofReferences.json`` for ``clCode``. ``"MIF"`` and ``"XIF"``
            (``flowCode``), ``"BE"`` and ``"TM"`` (``clCode``), ``typeCode``,
            ``breakdownMode`` and ``aggregateBy`` carry no words. ``mosCode`` lists
            ``ModeOfSupply.json``'s ids, while ``mos_code`` takes ``"0"`` to ``"4"``, the
            values that ``data/v1/get`` filtered by, where it refused ``"Mode 1"``, as the
            list's note says.
    """
    request = validate_code_list(param)
    packaged = PackagedList.load(PACKAGE, param)
    rows: list[CodeValue] = list(packaged.parse(PACKAGED_LISTS[param], source=SOURCE))
    meta = packaged.meta(SOURCE, request=request)
    if param in NOTED_LISTS and packaged.note:
        # Through the constructor, so that core's check of each note reads them (conventions §4).
        left_out = [match.group() for match in LEFT_OUT.finditer(packaged.note)]
        meta = ResultMeta(**meta.model_dump(exclude={"notes"}), notes=left_out)
    return Result(data=rows, meta=meta)


async def list_classifications_async(*, category: str | None = None) -> Result[list[Reference]]:
    """List UN Comtrade's reference files, the product classifications among them, by category.

    Answered from upstream's index of the files, ``ListofReferences.json``, as packaged
    with this version (``reference/ListofReferences.json``), without an upstream call;
    ``meta.retrieved_at`` is when the package fetched it, ``meta.vintage`` is ``None``.
    28 rows when packaged, one per file: its ``category`` (``"flow"``, ``"reporter"``,
    ``"cmd:HS"``), the ``variable`` it lists (``"Product [HS 2022]"``), upstream's
    ``description`` and where the file is served, ``fileuri``. A category
    ``cmd:<clCode>`` is a product classification, 19 of them: the ``cl_code`` that
    ``list_commodities`` takes (``"cmd:H6"`` is ``"H6"``, HS 2022); ``count_data`` and
    ``get_data`` refuse the HS editions, ``"H0"`` to ``"H6"``, and take ``"HS"``.

    Args:
        category: Keep the row of this category, as upstream writes it, e.g.
            ``"cmd:HS"``, ``"cmd:H6"``, ``"cmd:EB10"``, ``"flow"``, ``"reporter"``,
            ``"qtyunit"``. Omit for every row.
    """
    request = validate_reference_category(category)
    packaged = PackagedList.load(PACKAGE, "ListofReferences")
    rows = [
        row
        for row in packaged.parse(Reference, source=SOURCE)
        if category is None or row.category == category
    ]
    return Result(data=rows, meta=packaged.meta(SOURCE, request=request))


async def list_trade_data_items_async() -> Result[list[TradeDataItem]]:
    """List what each column of UN Comtrade's trade data means, and where it occurs.

    Answered from upstream's ``TradeDataItems.json`` as packaged with this version
    (``reference/TradeDataItems.json``), without an upstream call; ``meta.retrieved_at`` is
    when the package fetched it, ``meta.vintage`` is ``None``. 50 rows when packaged, one per
    column as upstream spells it (``data_item``, e.g. ``"primaryValue"``), with upstream's
    ``description`` ("Primary trade values (taken from CIF or FOB values)") and whether it
    occurs in the data API for goods and for services and in the final and the tariff-line
    bulk files. No arguments.
    """
    packaged = PackagedList.load(PACKAGE, "TradeDataItems")
    rows = packaged.parse(TradeDataItem, source=SOURCE)
    return Result(data=rows, meta=packaged.meta(SOURCE, request={}))


get_bilateral_data = sync(get_bilateral_data_async)
get_comtrade_releases = sync(get_comtrade_releases_async)
count_data = sync(count_data_async)
get_data = sync(get_data_async)
get_data_availability = sync(get_data_availability_async)
get_data_availability_preview = sync(get_data_availability_preview_async)
get_data_preview = sync(get_data_preview_async)
get_live_update = sync(get_live_update_async)
get_mbs = sync(get_mbs_async)
get_mbs_preview = sync(get_mbs_preview_async)
get_metadata = sync(get_metadata_async)
get_metadata_preview = sync(get_metadata_preview_async)
get_suv = sync(get_suv_async)
get_tariffline_availability = sync(get_tariffline_availability_async)
get_tariffline_availability_preview = sync(get_tariffline_availability_preview_async)
get_tariffline_data = sync(get_tariffline_data_async)
get_tariffline_data_preview = sync(get_tariffline_data_preview_async)
get_trade_balance = sync(get_trade_balance_async)
get_trade_matrix = sync(get_trade_matrix_async)
get_world_share = sync(get_world_share_async)
list_classifications = sync(list_classifications_async)
list_codes = sync(list_codes_async)
list_commodities = sync(list_commodities_async)
list_partners = sync(list_partners_async)
list_reporters = sync(list_reporters_async)
list_trade_data_items = sync(list_trade_data_items_async)
