"""Packaged reference data for UN Comtrade and the checks run before a call (conventions §3).

Small, stable upstream lists and tables ship inside the package under ``reference/`` so
lookups and checks need no network call; ``scripts/refresh_reference.py`` writes them,
never by hand. ``reference/README.md`` carries the provenance of every file. Each is a
packaged-list file,
``reference/<name>.json``, read with ``xippios.core.PackagedList.load(PACKAGE, name)``
(sdk-core ADR-0041): a list's records carry the value under the parameter's name and the
fields upstream words it in, under upstream's names, parsed into the list's model
(``PACKAGED_LISTS``), a table's records upstream's columns, parsed into its row model
(``PACKAGED_TABLES``). ``validate_get`` checks the arguments of a ``data/v1/get`` call
against them, and the free-form ones by shape, before anything is sent (sdk-core ADR-0007);
``validate_datasets`` does the same for ``data/v1/getDa``, ``data/v1/getMetadata`` and
``data/v1/getDaTariffline``, ``validate_tariffline`` for ``data/v1/getTariffline``,
``validate_suv`` for ``data/v1/getSUV``, ``validate_trade_matrix`` for
``data/v1/getTradeMatrix``, ``validate_mbs`` for ``data/v1/getMBS`` and its keyless twin
``public/v1/getMBS``, against the values their documents list and by shape,
``validate_trade_balance`` and ``validate_bilateral_data`` for the Tools operations
``tools/v1/getTradeBalance`` and ``tools/v1/getBilateralData``, ``validate_world_share``
for ``public/v1/getWorldShare`` and ``validate_preview`` for ``public/v1/preview`` and
``public/v1/previewTariffline``; the keyless twins of ``getMetadata``, ``getDa`` and
``getDaTariffline`` take ``validate_datasets``.

Several values of one filter are one argument, one code or a list of codes, and a text with
a comma is refused; ``joined`` writes a list as the comma-separated text UN Comtrade takes
(conventions §2, sdk-core ADR-0061, decision 1). Each check refuses the first problem that it
finds and says that nothing was sent after its first sentence (conventions §5, sdk-core
ADR-0061, decision 7): a code of a packaged list or table by core's ``check`` of its
declaration in ``codes.py``, in core's words, and a period, a product code and a day by their
shape, in the package's. ``check_cmd_codes`` then judges the product codes that
``file_cmd_codes`` picks against the classification file that a task fetches without the
key, and says that the file was asked for.
"""

import functools
import json
import re
from collections.abc import Callable, Mapping, Sequence
from datetime import date
from typing import Any

from xippios.core import (
    InvalidRequestError,
    PackagedCodes,
    PackagedList,
    UpstreamModel,
    closest,
    nearest,
)

from xippios.comtrade._client import SOURCE
from xippios.comtrade.codes import (
    AGGREGATE_BY,
    BREAKDOWN_MODES,
    CATEGORIES,
    CL_CODES,
    CUSTOMS_CODES,
    FLOW_CODES,
    FREQ_CODES,
    MOT_CODES,
    PACKAGE,
    PARTNERS,
    QTY_UNIT_CODES,
    REPORTERS,
    TYPE_CODES,
)
from xippios.comtrade.errors import MAX_PERIODS, RECORD_LIMIT, SERIES, over_mcp
from xippios.comtrade.models import (
    AggregateByValue,
    BreakdownModeValue,
    ClCodeValue,
    CodeValue,
    CountryAreaCodeIso,
    CustomsCodeValue,
    FlowCodeValue,
    FreqCodeValue,
    MosCodeValue,
    MotCodeValue,
    PartnerArea,
    QtyUnitCodeValue,
    Reference,
    Reporter,
    TradeDataItem,
    TypeCodeValue,
)

__all__ = [
    "CL_CODES_FROM_SPEC",
    "EVERY_CMD_CODE",
    "FILE_ASKED",
    "FILTERING_MOS_CODES",
    "MBS_PERIOD_TYPES",
    "MBS_SERIES_TYPES",
    "MBS_TABLE_TYPES",
    "PACKAGE",
    "PACKAGED_LISTS",
    "PACKAGED_TABLES",
    "RECENT",
    "SUV_FLOW_CODES",
    "TOOLS_CL_CODES",
    "TOOLS_FLOW_CODES",
    "TRADE_MATRIX_CL_CODE",
    "TRADE_MATRIX_FLOW_CODES",
    "TRADE_MATRIX_FREQ_CODE",
    "UNANSWERED_CL_CODES",
    "UNANSWERED_FREQUENCIES",
    "UNANSWERED_PERIODS",
    "UNANSWERED_TARIFFLINE_CL_CODES",
    "WORLD_SHARE_CUT",
    "Codes",
    "TextCodes",
    "calls_of",
    "check_cmd_codes",
    "classification_files",
    "file_cmd_codes",
    "joined",
    "validate_bilateral_data",
    "validate_classification_file",
    "validate_code_list",
    "validate_datasets",
    "validate_get",
    "validate_mbs",
    "validate_preview",
    "validate_reference_category",
    "validate_suv",
    "validate_tariffline",
    "validate_trade_balance",
    "validate_trade_matrix",
    "validate_world_share",
]

Codes = str | int | Sequence[str | int]
"""One area code or period, or a list of them: ``"757"``, ``757``, ``[757, 842]``, ``"2023"``."""

TextCodes = str | Sequence[str]
"""One text code, or a list of them: ``"X"``, ``["M", "X"]``, ``["C00", "C01"]``."""

PACKAGED_LISTS: Mapping[str, type[CodeValue]] = {
    "typeCode": TypeCodeValue,
    "freqCode": FreqCodeValue,
    "clCode": ClCodeValue,
    "flowCode": FlowCodeValue,
    "customsCode": CustomsCodeValue,
    "motCode": MotCodeValue,
    "aggregateBy": AggregateByValue,
    "breakdownMode": BreakdownModeValue,
    "mosCode": MosCodeValue,
    "qtyUnitCode": QtyUnitCodeValue,
}
"""Lists that ship as ``reference/<name>.json``, named after the upstream parameter, and the
model of their records; keep in step with the refresh script."""

PACKAGED_TABLES: Mapping[str, type[UpstreamModel]] = {
    "Reporters": Reporter,
    "partnerAreas": PartnerArea,
    "country_area_code_iso": CountryAreaCodeIso,
    "TradeDataItems": TradeDataItem,
    "ListofReferences": Reference,
}
"""Tables that ship as ``reference/<name>.json``, named after the upstream file, and their
row model; keep in step with the refresh script."""

CL_CODES_FROM_SPEC: tuple[str, ...] = ("BE", "TM")
"""The ``clCode`` values the packaged list takes from the spec, not from ``ListofReferences.json``.

The spec's ``clCode`` enum lists them and upstream accepted both on ``data/v1/get``
(``count_cl_code_be.json``, ``count_cl_code_tm.json``), so ``clCode.json`` adds them, as
its ``note`` records; upstream serves no classification file for them
(``docs/upstream/OBSERVED.md``, "``BE``, ``TM``, ``MIF`` and ``XIF``: values of the spec that
the reference files lack").
"""


def _rows[M: UpstreamModel](name: str, model: type[M]) -> list[M]:
    """The packaged table ``name`` parsed into ``model``, its row model in ``PACKAGED_TABLES``."""
    return PackagedList.load(PACKAGE, name).parse(model, source=SOURCE)


_DIGITS = re.compile(r"\d+")
"""A text of digits, which ``int`` reads, those outside ASCII among them."""
_PERIOD = re.compile(r"\d{4}(0[1-9]|1[0-2])?")
_KEYWORD = re.compile(r"TOTAL|AG[1-6]", re.IGNORECASE)
_WILDCARD = r"(\*|\?+)?"
_CMD_SHAPES: dict[str, tuple[re.Pattern[str], str]] = {
    "goods": (re.compile(r"\d+" + _WILDCARD), "digits, e.g. '0901' or '27??'"),
    "sitc": (re.compile(r"\d+X*" + _WILDCARD), "digits with optional trailing X, e.g. '001X'"),
    "services": (
        re.compile(r"[0-9A-Za-z]+(\.[0-9A-Za-z]+)*" + _WILDCARD),
        "letters, digits and dots, e.g. '205', 'SC1' or '10.1.1'",
    ),
}
"""Shapes of product codes, by family of ``clCode``.

As the classification files that ``ListofReferences.json`` links hold them
(``docs/upstream/OBSERVED.md``, "The shapes of the product codes"): HS and BEC codes are
digit strings, SITC codes digits with trailing ``X`` (``0011X``), EBOPS codes letters,
digits and dots (``205X``, ``SC11z``, ``10.1.1.2``). Every family also takes ``TOTAL``,
which the spec's example answer holds, and the aggregation levels ``AG1`` to ``AG6``, as
0.3.0 did: ``AG2`` and ``AG4`` stand in recorded HS queries that upstream answered, ``AG6``
in the example answer of the async ``getDa`` in ``apidocs/comtradeAsync.json``, and
``AG1``, ``AG3`` and ``AG5`` in no page of the snapshot and no recording, though no page
rules them out. A trailing ``*`` or
``?`` is a wildcard (``help/how-do-i-use-wildcards-to-query-data.md``;
``tests/fixtures/get/count_cmd_code_wildcard.json`` counts 113 records for ``27??``).
"""


def _family(cl_code: str) -> str:
    if cl_code.startswith("EB"):
        return "services"
    if cl_code == "SS" or re.fullmatch(r"S\d", cl_code):
        return "sitc"
    return "goods"


_UNSENT = "Nothing was sent."
"""The sentence after the first of each refusal before a request (conventions §5)."""


def _refused(first: str, rest: str = "") -> InvalidRequestError:
    """A refusal of the package's own: its first sentence, that nothing was sent, the rest."""
    return InvalidRequestError(f"{first}. {_UNSENT}{' ' + rest if rest else ''}", source=SOURCE)


UNANSWERED_FREQUENCIES: frozenset[tuple[str, str]] = frozenset({("A", "M"), ("M", "A")})
"""The pairs of ``freq_code`` and the frequency a period's form implies that UN Comtrade
answered with no row where it was asked, each refused before the call: ``("A", "M")`` is a
month with ``A``.

A month, ``YYYYMM``, implies ``M`` and a year, ``YYYY``, ``A``; the refusal names the frequency
the period implies (https://github.com/xippios/sdk-comtrade/issues/31). Six operations answered
both pairs with HTTP 200 and no row for Switzerland, where ``A`` with the year answers its
rows: ``data/v1/get``, ``data/v1/getDa``, ``data/v1/getMetadata``,
``tools/v1/getTradeBalance``, ``tools/v1/getBilateralData`` and ``public/v1/getWorldShare``
(``docs/upstream/OBSERVED.md``, "A month with ``A`` and a year with ``M`` answer no row"). The
refusal on the others follows those six without a recording of their own:
``data/v1/getTariffline``, ``data/v1/getDaTariffline``, ``data/v1/getSUV``, the five under
``public/v1`` that the ``_preview`` tasks with a ``freq_code`` call, and
``data/v1/getTradeMatrix``, whose spec lists ``A`` and years alone, which
``validate_trade_matrix`` checks itself. Both ``getMBS`` take no ``freqCode``: ``validate_mbs``
compares their ``period_type``, a list of the MBS's own, with no period, since no recording
shows what ``getMBS`` answers to two that differ.
"""

UNANSWERED_CL_CODES: Mapping[str, str] = {
    "H0": "HS",
    "H1": "HS",
    "H2": "HS",
    "H3": "HS",
    "H4": "HS",
    "H5": "HS",
    "H6": "HS",
}
"""The classifications that ``data/v1/get`` answers with HTTP 500, each with the one to ask
instead, refused before the call by ``count_data`` and ``get_data``: every HS edition.
``H6`` answered HTTP 500 to every try (https://github.com/xippios/sdk-comtrade/issues/28;
``docs/upstream/OBSERVED.md``, "The classification ``H6`` answers HTTP 500"), and ``H0`` to
``H5`` each where a reporter used it, while they counted 0 with HTTP 200 where it did not
(https://github.com/xippios/sdk-comtrade/issues/29; "An HS edition answers HTTP 500 where a
reporter used it"). The rows of ``HS`` name the edition each reporter used.
"""

UNANSWERED_TARIFFLINE_CL_CODES: Mapping[str, str] = {"H6": "HS"}
"""The classifications that ``data/v1/getTariffline`` answers with HTTP 500, each with the one
to ask instead, refused before the call by ``get_tariffline_data``: ``H6``, which it answered
with HTTP 500 for Switzerland's 2023, which reported in it, as ``data/v1/get`` did
(``docs/upstream/OBSERVED.md``, "The classification ``H6`` answers HTTP 500 on the tariff
lines"; https://github.com/xippios/sdk-comtrade/issues/24). The other editions were not asked
there.
"""

UNANSWERED_PERIODS: tuple[str, ...] = ("recent",)
"""The words of ``getWorldShare``'s ``period`` that it answers with HTTP 500, refused before
the call by ``get_world_share``: ``recent``, which the spec lists, answered HTTP 500 to every
try (https://github.com/xippios/sdk-comtrade/issues/28; ``docs/upstream/OBSERVED.md``,
"``period=recent`` answers HTTP 500")."""

TOOLS_CL_CODES: tuple[str, ...] = ()
"""The classifications of the Tools spec's ``clCode`` enum that the packaged list lacks and
both Tools answered, taken by ``get_trade_balance`` and ``get_bilateral_data`` alone; none
has a classification file (https://github.com/xippios/sdk-comtrade/issues/29). None: both
Tools answered ``BE4``, ``BE5`` and ``EBSDMX`` with HTTP 400 (``docs/upstream/OBSERVED.md``,
"The Tools refuse ``BE4``, ``BE5`` and ``EBSDMX``")."""

WORLD_SHARE_CUT: int | None = None
"""The rows at which ``getWorldShare`` cuts an answer of every reporter and every period, so
that a call without ``reporter_code`` and ``period`` is refused before it is sent; ``None``
where no recording shows the answer cut (https://github.com/xippios/sdk-comtrade/issues/75).
``None``: the answer of every reporter and every period came back whole, 12,575 rows
(``docs/upstream/OBSERVED.md``, "``getWorldShare`` answers one row for each reporter and
period")."""

FILTERING_MOS_CODES: tuple[str, ...] = ("0", "1", "2", "3", "4")
"""The values of ``mosCode`` that a recording shows filtering, the ones ``mos_code`` takes.

``data/v1/get`` counted Switzerland's 2023 service exports in ``EB10`` one row with ``0`` and
none with ``1``, ``2``, ``3`` or ``4``, and refused ``ModeOfSupply.json``'s ``Mode 1`` with
HTTP 400 (``docs/upstream/OBSERVED.md``, "``mosCode`` filters, though no spec lists it";
https://github.com/xippios/sdk-comtrade/issues/26).
"""

EVERY_CMD_CODE = re.compile(r"ALL", re.IGNORECASE)
"""``cmdCode=ALL``, every product code of the classification, which ``data/v1/get`` answered
and which reads no classification file, as ``TOTAL`` reads none: Switzerland's 2023 exports
count 50,644 records with it, 32 with ``TOTAL`` (``docs/upstream/OBSERVED.md``,
"``cmdCode=ALL`` counts more than ``TOTAL``";
https://github.com/xippios/sdk-comtrade/issues/76). ``count_data`` and ``get_data`` take it;
the Tools, which were not asked, do not."""


def _members(argument: str, value: Codes) -> list[str | int]:
    """The codes of ``value``, one code or a list of them, in the caller's order and form.

    Raises:
        InvalidRequestError: ``value`` is a text with a comma, which names the list to pass,
            a list without a code, or no sequence, such as a set, which ``joined`` would send
            as given.
    """
    held: object = value  # a caller outside the types, a set among them, reaches this check
    if not isinstance(held, str | int | Sequence):
        raise _refused(
            f"{argument} takes one code or a list of codes, not a {type(held).__name__}, {held!r}"
        )
    given: list[str | int] = [value] if isinstance(value, str | int) else list(value)
    if any(isinstance(code, str) and "," in code for code in given):
        listed = [part.strip() for code in given for part in str(code).split(",") if part.strip()]
        if listed:
            raise _refused(
                f"{argument} takes several codes as a list, {json.dumps(listed)}, not a text "
                f"with commas, {value!r}"
            )
        given = []
    if not given:
        raise _refused(
            f"{argument} lists no code: give one code or a list of codes, or leave {argument} out"
        )
    return given


def joined(request: Mapping[str, Any]) -> dict[str, Any]:
    """The arguments as a wrapper sends them: a list of codes as UN Comtrade's text.

    UN Comtrade takes several values of one parameter separated by commas ("Multi value
    input should be in the form of csv", ``docs/upstream/apidocs/comtrade.json``), so a
    list ``[757, 842]`` is sent as ``757,842``; every other value is passed on as given.
    """
    return {
        name: (
            ",".join(str(code) for code in value)
            if isinstance(value, Sequence) and not isinstance(value, str)
            else value
        )
        for name, value in request.items()
    }


_SPEC_LIST = (
    "UN Comtrade's spec lists every value of {param}, so the package refuses another before "
    "the call. list_codes({param!r}) lists them {tool}."
)
"""``UnknownCode``'s reason for a value of a list read from the spec."""

_REFUSED_UPSTREAM = (
    "UN Comtrade refuses a {param} it does not have with HTTP 400, so the package refuses it "
    "before the call. list_codes({param!r}) lists every code {tool}."
)
"""``UnknownCode``'s reason for a ``clCode`` or ``flowCode`` value: upstream's HTTP 400.

``tests/fixtures/get/count_cl_code_be5.json`` and ``count_flow_code_unknown.json``.
"""

_UNKNOWN_DIMENSION = (
    "UN Comtrade's answer to a customs or transport code it does not have is not recorded, "
    "so the package refuses it before the call, as it does an unknown area. "
    "list_codes({param!r}) lists every code {tool}."
)
"""``UnknownCode``'s reason for a customs or transport code, whose upstream answer is unseen."""

_UNKNOWN_UNIT = (
    "UN Comtrade's answer to a quantity unit it does not have is not recorded, so the package "
    "refuses it before the call, as it does an unknown area. list_codes({param!r}) lists every "
    "code {tool}."
)
"""``UnknownCode``'s reason for a quantity unit code, whose upstream answer is unseen."""


def _reason_of(reason: str, param: str) -> str:
    return reason.format(param=param, tool=over_mcp("list_codes"))


_LISTS: Mapping[str, tuple[PackagedCodes, str]] = {
    "typeCode": (TYPE_CODES, _reason_of(_SPEC_LIST, "typeCode")),
    "freqCode": (FREQ_CODES, _reason_of(_SPEC_LIST, "freqCode")),
    "clCode": (CL_CODES, _reason_of(_REFUSED_UPSTREAM, "clCode")),
    "flowCode": (FLOW_CODES, _reason_of(_REFUSED_UPSTREAM, "flowCode")),
    "customsCode": (CUSTOMS_CODES, _reason_of(_UNKNOWN_DIMENSION, "customsCode")),
    "motCode": (MOT_CODES, _reason_of(_UNKNOWN_DIMENSION, "motCode")),
    "qtyUnitCode": (QTY_UNIT_CODES, _reason_of(_UNKNOWN_UNIT, "qtyUnitCode")),
    "aggregateBy": (AGGREGATE_BY, _reason_of(_SPEC_LIST, "aggregateBy")),
    "breakdownMode": (BREAKDOWN_MODES, _reason_of(_SPEC_LIST, "breakdownMode")),
}
"""Each packaged list an argument is checked against, by upstream's parameter, and the reason
its refusal gives."""


def _check_list(argument: str, value: TextCodes | None, upstream: str) -> None:
    """Refuse the first code of ``value`` that the packaged list ``upstream`` lacks."""
    if value is None:
        return
    listed, reason = _LISTS[upstream]
    listed.check(argument, _members(argument, value), reason=reason)


_AREA_TABLES: dict[str, tuple[PackagedCodes, str]] = {
    "reporter": (REPORTERS, "list_reporters"),
    "partner": (PARTNERS, "list_partners"),
}
"""Kind of area code: (the table's codes, the task that lists them)."""


@functools.cache
def _areas(kind: str) -> dict[str, tuple[str, str]]:
    """Codes of the reporter or partner table: code to (description, ISO alpha-3)."""
    if kind == "reporter":
        return {
            str(row.reporter_code): (row.reporter_desc.strip(), row.reporter_code_iso_alpha3)
            for row in _rows("Reporters", Reporter)
        }
    return {
        str(row.partner_code): (row.partner_desc.strip(), row.partner_code_iso_alpha3)
        for row in _rows("partnerAreas", PartnerArea)
    }


@functools.cache
def _iso3() -> dict[str, str]:
    return {
        str(row.country_area_code): row.iso3
        for row in _rows("country_area_code_iso", CountryAreaCodeIso)
    }


_UNKNOWN_CODE = (
    "UN Comtrade answers a code it does not have with count 0, so the package refuses it "
    "before the call."
)
"""``UnknownCode``'s reason for an area code (conventions §5): 756, no reporter, counted 0.

``tests/fixtures/get/count_not_a_reporter_756.json``.
"""


def _reason(kind: str) -> str:
    """The reason of the refusal of an area code, with the task that lists the codes."""
    _, task = _AREA_TABLES[kind]
    return f"{_UNKNOWN_CODE} {task} lists every code {over_mcp(task)}."


def _same_area(member: str, kind: str) -> str | None:
    """The code of ``kind`` with the ISO alpha-3 of the area code ``member``, if any.

    ``country_area_code_iso.json`` gives the ISO alpha-3 of every reporter and partner code,
    and a code of the table with the same alpha-3 is the same area: 756, Switzerland as a
    partner, is 757 among the reporters.
    """
    alpha3 = _iso3().get(member)
    same = [code for code, (_, iso3) in _areas(kind).items() if alpha3 and iso3 == alpha3]
    return same[0] if same else None


def _closest_area(kind: str) -> Callable[[Any, Mapping[Any, str]], list[tuple[int, str]]]:
    """Comtrade's own strategy for the closest code of ``kind``: ``check``'s ``closest``.

    The code of the same area by its ISO alpha-3 (conventions §5), else core's ``nearest``
    codes by number; none for a text, which core then names by name.
    """

    def strategy(member: Any, names: Mapping[Any, str]) -> list[tuple[int, str]]:
        if isinstance(member, bool) or not isinstance(member, int):
            return []
        same = _same_area(str(member), kind)
        if same is not None:
            return [(int(same), _areas(kind)[same][0])]
        return list(nearest(member, names))

    return strategy


@functools.cache
def _other_table(kind: str) -> dict[str, str]:
    """``check``'s hints for the codes of the other table alone: 0 World is a partner only.

    A code of the other table whose area this table holds under another code is left to
    ``_closest_area``, which names that code.
    """
    other = "partner" if kind == "reporter" else "reporter"
    return {
        code: f"{code} ({desc}) is a {other} code only."
        for code, (desc, _) in _areas(other).items()
        if code not in _areas(kind) and _same_area(code, kind) is None
    }


def _check_areas(argument: str, value: Codes | None, kind: str) -> None:
    """Refuse the first area code of ``value`` that the reporter or partner table lacks.

    The table's codes are integers, so a text of digits that is its integer's own text,
    ``"757"``, is checked as that integer, by one call of core's ``check`` (sdk-core
    ADR-0045), and the value is sent as given. A text whose digits are not its integer's
    own, ``"0757"`` or digits outside ASCII, which ``int`` reads as 757, is checked as its
    text, which the table lacks, with a hint that names the code as UN Comtrade writes it,
    and core's check refuses any other text in its own words.
    """
    if value is None:
        return
    codes: list[str | int] = []
    written: dict[str, str] = {}
    for code in _members(argument, value):
        if isinstance(code, str) and _DIGITS.fullmatch(code):
            number = int(code)
            if str(number) == code:
                codes.append(number)
                continue
            written[code] = (
                f"UN Comtrade writes this code {number}, in the digits 0 to 9 without a "
                "leading zero."
            )
        codes.append(code)
    listed, _ = _AREA_TABLES[kind]
    listed.check(
        argument,
        codes,
        hints={**_other_table(kind), **written},
        closest=_closest_area(kind),
        reason=_reason(kind),
    )


def _check_period(
    value: Codes | None,
    *,
    max_periods: int | None = MAX_PERIODS,
    series: bool = False,
    unasked: str | None = None,
) -> None:
    """Refuse the first period of no year's or month's shape, then more periods than allowed.

    ``series`` takes up to ``SERIES.value`` periods, the ceiling in force, which core's check
    refuses past it, saying that nothing was sent and, below 120, naming ``--split-periods``,
    and refuses first a period listed twice, which past ``MAX_PERIODS`` could fall into two
    calls and come back twice (``_check_once``); else ``max_periods`` bounds them, ``None``
    for no bound, and a list goes to upstream as given. UN Comtrade was recorded refusing a
    13th on ``data/v1/get`` and ``tools/v1/getTradeBalance`` alone (``docs/upstream/OBSERVED.md``,
    "A thirteenth period: HTTP 400"), so the refusal gives the bound as UN Comtrade's there, and
    as the package's own on ``unasked``, the operation of a task that keeps it though no
    recording asked that operation for a 13th
    (https://github.com/xippios/sdk-comtrade/issues/132).
    """
    if value is None:
        return
    members = _members("period", value)
    for member in members:
        if isinstance(member, bool) or not _PERIOD.fullmatch(str(member)):
            raise _refused(
                f"period {member!r} is neither a year (YYYY, e.g. '2023') nor a month "
                "(YYYYMM, e.g. '202305')"
            )
    if series:
        _check_once(members)
        SERIES.check(len(members))
    elif max_periods is not None and len(members) > max_periods:
        if unasked is not None:
            raise _refused(
                f"period lists {len(members)} periods, more than the {max_periods} that the "
                f"package sends in one call of {unasked}",
                f"No recording shows what UN Comtrade answers to a {max_periods + 1}th there; "
                "data/v1/get and tools/v1/getTradeBalance refused one. Split the query by period.",
            )
        raise _refused(
            f"period lists {len(members)} periods; UN Comtrade takes at most {MAX_PERIODS} per "
            "call, so split the query by period"
        )


def _check_once(members: list[str | int]) -> None:
    """Refuse the first period listed twice, ``"2023"`` and ``2023`` being one period.

    ``get_data`` sends more than ``MAX_PERIODS`` periods in calls and joins their rows, so a
    period in two calls would come back twice and count twice toward ``RECORD_LIMIT``; it
    refuses the repeat within one call too, so that its two paths agree
    (https://github.com/xippios/sdk-comtrade/pull/96).
    """
    seen: set[str] = set()
    for member in members:
        if str(member) in seen:
            raise _refused(f"period {member!r} is listed twice", "Ask for each period once.")
        seen.add(str(member))


def calls_of(period: Codes | None) -> list[list[str | int]]:
    """The periods of ``period`` in the calls ``get_data`` sends them in, ``MAX_PERIODS`` each.

    In the caller's order and form, ``[]`` for no period and one call for at most
    ``MAX_PERIODS``. A validator checked ``period`` before.
    """
    if period is None:
        return []
    members = _members("period", period)
    return [members[start : start + MAX_PERIODS] for start in range(0, len(members), MAX_PERIODS)]


_SUMS_EACH_CALL = "names period, which UN Comtrade would sum within each call apart"
"""What ``aggregate_by`` with ``period`` does to the calls of more than ``MAX_PERIODS`` periods."""

_CAPS_EACH_CALL = "would cap the rows of each call apart"
"""What ``max_records`` does to the calls of more than ``MAX_PERIODS`` periods."""


def _check_one_call(
    argument: str, value: object, period: Codes | None, does: str, instead: str
) -> None:
    """Refuse ``argument`` beside more periods than one call takes: one call alone answers it.

    ``get_data`` sends more than ``MAX_PERIODS`` periods in calls of ``MAX_PERIODS``, and
    ``does`` says what the argument does to each call apart, which no answer of the calls
    together would show; ``instead`` closes the refusal.
    """
    calls = calls_of(period)
    if value is None or len(calls) < 2:
        return
    periods = sum(len(call) for call in calls)
    raise _refused(
        f"{argument} {value!r} {does}, and {periods} periods go in {len(calls)} calls of at most "
        f"{MAX_PERIODS}",
        f"Ask for at most {MAX_PERIODS} periods, or {instead}.",
    )


def _check_frequency(freq_code: str, period: Codes | None) -> None:
    """Refuse the first period whose implied frequency ``freq_code`` is not answered with.

    A month implies ``M`` and a year ``A``; ``UNANSWERED_FREQUENCIES`` holds the pairs and
    says which operations answered them with no row. ``_check_period`` checked each period's
    shape before.
    """
    if period is None:
        return
    for member in _members("period", period):
        implied = "M" if len(str(member)) == 6 else "A"
        if (freq_code, implied) in UNANSWERED_FREQUENCIES:
            form = "month" if implied == "M" else "year"
            raise _refused(
                f"period {str(member)!r} is a {form}, which implies freq_code {implied!r}, "
                f"not {freq_code!r}"
            )


def _check_cl_code(cl_code: str, answered: Sequence[str] = ()) -> None:
    """Refuse a ``cl_code`` that the packaged list lacks, but one the operation answered."""
    if cl_code in answered:
        return
    _check_list("cl_code", cl_code, "clCode")


def _check_answered_cl_code(cl_code: str, *, tariff_lines: bool = False) -> None:
    """Refuse a classification that the operation answers with HTTP 500, naming another.

    The one to ask instead stands in ``UNANSWERED_CL_CODES`` for ``data/v1/get``, or with
    ``tariff_lines`` in ``UNANSWERED_TARIFFLINE_CL_CODES`` for ``data/v1/getTariffline``.
    """
    unanswered = UNANSWERED_TARIFFLINE_CL_CODES if tariff_lines else UNANSWERED_CL_CODES
    operation = "data/v1/getTariffline" if tariff_lines else "data/v1/get"
    instead = unanswered.get(cl_code)
    if instead is not None:
        raise _refused(
            f"cl_code {cl_code!r} is answered with HTTP 500 by UN Comtrade's {operation}",
            f"Ask for {instead!r} instead: its rows name the edition each reporter used in "
            "classification_code.",
        )


def _either(codes: Sequence[str]) -> str:
    """Codes in prose, ``'0' or '1'``, ``'0', '1' or '2'``."""
    quoted = [repr(code) for code in codes]
    return quoted[0] if len(quoted) == 1 else f"{', '.join(quoted[:-1])} or {quoted[-1]}"


def _check_mos_code(value: object) -> None:
    """Refuse a ``mos_code`` that is not one value of ``FILTERING_MOS_CODES``."""
    if value is None:
        return
    if isinstance(value, list | tuple):
        raise _refused(f"mos_code takes one mode of supply, not a list: {value!r}")
    if value not in FILTERING_MOS_CODES:
        raise _refused(
            f"mos_code {value!r} is not a mode of supply that UN Comtrade was recorded "
            f"filtering by, {_either(FILTERING_MOS_CODES)}"
        )


def _check_max_records(value: object) -> None:
    """Refuse a ``max_records`` that is no number of rows from 1 to ``RECORD_LIMIT``."""
    if value is None:
        return
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= RECORD_LIMIT:
        raise _refused(
            f"max_records {value!r} is not a number of rows from 1 to {RECORD_LIMIT:,}, the "
            "most UN Comtrade serves in one call"
        )


def _check_cmd_code(value: TextCodes | None, cl_code: str, *, every: bool = False) -> None:
    """Refuse the first product code of neither a keyword's nor its classification's shape.

    ``every`` admits ``EVERY_CMD_CODE``, ``ALL``, which ``data/v1/get`` alone answered.
    """
    if value is None:
        return
    shape, example = _CMD_SHAPES[_family(cl_code)]
    words = "'TOTAL', 'ALL', 'AG2'" if every else "'TOTAL', 'AG2'"
    for member in _members("cmd_code", value):
        if not isinstance(member, str) or not (
            _KEYWORD.fullmatch(member)
            or (every and EVERY_CMD_CODE.fullmatch(member))
            or shape.fullmatch(member)
        ):
            raise _refused(
                f"cmd_code {member!r} is not a {cl_code} product code: use {words}, "
                f"'AG4', 'AG6' or codes made of {example}"
            )


def file_cmd_codes(cl_code: str, cmd_code: TextCodes | None, *, every: bool = False) -> list[str]:
    """The product codes of ``cmd_code`` that the classification file of ``cl_code`` judges.

    None of ``TOTAL`` and ``AG1`` to ``AG6``, which read no file, nor of ``ALL`` where
    ``every`` admits it, and none where ``cl_code`` has no file, ``BE`` and ``TM``
    (``CL_CODES_FROM_SPEC``) and a classification of the Tools alone (``TOOLS_CL_CODES``),
    whose codes keep the check by shape alone. A validator checked each code's shape before,
    so each is a text.
    """
    if cmd_code is None or cl_code not in classification_files():
        return []
    return [
        str(member)
        for member in _members("cmd_code", cmd_code)
        if not _KEYWORD.fullmatch(str(member))
        and not (every and EVERY_CMD_CODE.fullmatch(str(member)))
    ]


FILE_ASKED = "The file was asked for without the key, and nothing else was sent."
"""What a refusal after the classification file says was sent (conventions §5)."""


def _named(pairs: Sequence[tuple[str, str]]) -> str:
    """Codes with their text in prose, ``52 (52 - Transport equipment, other)``.

    A text's runs of white space are collapsed, as core's refusals show a name (sdk-core
    ADR-0045, decision 3).
    """
    return ", ".join(f"{code} ({' '.join(text.split())})" for code, text in pairs)


def check_cmd_codes(cl_code: str, codes: Sequence[str], listed: Mapping[str, str]) -> None:
    """Refuse the first of ``codes`` that the classification file of ``cl_code`` lacks.

    ``listed`` holds the file's codes, each to its text. A code passes where the file holds
    it as written, a wildcard where a code of the file begins with what precedes its ``*``
    or ``?``. UN Comtrade counts 0 for a product code it does not have ("A code that
    upstream does not have counts 0"), so the tasks refuse it after the file and before
    the keyed call (https://github.com/xippios/sdk-comtrade/issues/32).

    Raises:
        InvalidRequestError: Naming the code, the file, the closest codes by core's
            ``closest``, ``list_commodities`` and that the file alone was asked for; not
            core's ``UnknownCode``, whose text speaks of a packaged list.
    """
    file = f"{cl_code}.json"
    for code in codes:
        stem = code.rstrip("*?")
        if stem == code:
            if code in listed:
                continue
            first = f"cmd_code {code!r} is not a code of UN Comtrade's classification file {file}"
        else:
            if any(known.startswith(stem) for known in listed):
                continue
            first = (
                f"cmd_code {code!r} matches no code of UN Comtrade's classification file "
                f"{file}: none begins with {stem!r}"
            )
        near = closest(stem, listed)
        hint = f" Did you mean {_named(near)}?" if near else ""
        raise InvalidRequestError(
            f"{first}.{hint} {FILE_ASKED} list_commodities({cl_code!r}) lists the codes "
            f"{over_mcp('list_commodities')}.",
            source=SOURCE,
        )


def _set(**arguments: Any) -> dict[str, Any]:
    """The arguments that are set, as the caller gave them, in the order given."""
    return {name: value for name, value in arguments.items() if value is not None}


def validate_get(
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
    series: bool = False,
) -> dict[str, Any]:
    """Check the arguments of a ``data/v1/get`` call before anything is sent.

    Coded parameters are checked against the packaged lists, reporter codes against
    ``Reporters.json`` and partner and second-partner codes against ``partnerAreas.json``,
    each code of a list; periods and product codes by shape only, ``ALL`` among the
    keywords of a product code (``EVERY_CMD_CODE``), a period against ``freq_code`` by
    ``UNANSWERED_FREQUENCIES``, a classification against
    ``UNANSWERED_CL_CODES``, ``mos_code`` against ``FILTERING_MOS_CODES`` and ``max_records``
    from 1 to ``RECORD_LIMIT``. ``period`` takes at most ``MAX_PERIODS`` periods, one call's,
    and with ``series``, ``get_data``'s, up to ``SERIES.value``, sent in calls of
    ``MAX_PERIODS``: past one call, an ``aggregate_by`` that names ``period`` and a
    ``max_records`` are refused, since each would act on every call apart. With ``series`` a
    period listed twice is refused first, in a list of any length, ``"2023"`` and ``2023``
    being one period, since in two calls it would come back twice. Values are never
    rewritten. The checks run in the order of the arguments and the first problem ends them.

    Returns:
        The arguments that are set, under the task's parameter names, in signature order,
        as given: ``joined`` writes them as upstream takes them.

    Raises:
        UnknownCode: A code that its packaged list or table lacks, naming the list, its
            fetch date and the closest codes (conventions §5); an ``InvalidRequestError``.
        InvalidRequestError: Any other first problem, a text with a comma among them, and
            that nothing was sent.
    """
    _check_list("type_code", type_code, "typeCode")
    _check_list("freq_code", freq_code, "freqCode")
    _check_list("cl_code", cl_code, "clCode")
    _check_answered_cl_code(cl_code)
    _check_areas("reporter_code", reporter_code, "reporter")
    _check_period(period, series=series)
    _check_frequency(freq_code, period)
    _check_areas("partner_code", partner_code, "partner")
    _check_areas("partner2_code", partner2_code, "partner")
    _check_cmd_code(cmd_code, cl_code, every=True)
    _check_list("flow_code", flow_code, "flowCode")
    _check_list("customs_code", customs_code, "customsCode")
    _check_list("mot_code", mot_code, "motCode")
    _check_mos_code(mos_code)
    _check_list("aggregate_by", aggregate_by, "aggregateBy")
    if aggregate_by is not None and "period" in _members("aggregate_by", aggregate_by):
        _check_one_call(
            "aggregate_by", aggregate_by, period, _SUMS_EACH_CALL, "leave period out of it"
        )
    _check_list("breakdown_mode", breakdown_mode, "breakdownMode")
    _check_max_records(max_records)
    _check_one_call("max_records", max_records, period, _CAPS_EACH_CALL, "leave it out")
    return _set(
        type_code=type_code,
        freq_code=freq_code,
        cl_code=cl_code,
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
    )


def validate_tariffline(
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
) -> dict[str, Any]:
    """Check the arguments of a ``data/v1/getTariffline`` call before anything is sent.

    ``validate_get``'s checks for the parameters the two share, ``period`` at most
    ``MAX_PERIODS`` periods, one call's, though no recording shows ``getTariffline`` refusing a
    13th (https://github.com/xippios/sdk-comtrade/issues/132), except that a classification is
    refused by ``UNANSWERED_TARIFFLINE_CL_CODES``, ``H6``, and that ``"ALL"`` is refused by
    shape, as by every task but ``count_data`` and ``get_data``, since only ``data/v1/get`` was
    recorded answering it. Product codes are checked by shape alone: a tariff line's code has the
    digits of its reporter's dataset, ``length_cmd_code``, which a classification file's codes
    need not have. Values are never rewritten, and the first problem ends the checks.

    Returns:
        The arguments that are set, under the task's parameter names, in signature order.

    Raises:
        UnknownCode: A code that its packaged list or table lacks (conventions §5).
        InvalidRequestError: Any other first problem, and that nothing was sent.
    """
    _check_list("type_code", type_code, "typeCode")
    _check_list("freq_code", freq_code, "freqCode")
    _check_list("cl_code", cl_code, "clCode")
    _check_answered_cl_code(cl_code, tariff_lines=True)
    _check_areas("reporter_code", reporter_code, "reporter")
    _check_period(period, unasked="data/v1/getTariffline")
    _check_frequency(freq_code, period)
    _check_areas("partner_code", partner_code, "partner")
    _check_areas("partner2_code", partner2_code, "partner")
    _check_cmd_code(cmd_code, cl_code)
    _check_list("flow_code", flow_code, "flowCode")
    _check_list("customs_code", customs_code, "customsCode")
    _check_list("mot_code", mot_code, "motCode")
    _check_max_records(max_records)
    return _set(
        type_code=type_code,
        freq_code=freq_code,
        cl_code=cl_code,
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


SUV_FLOW_CODES: tuple[str, ...] = ("M", "X")
"""The ``flowCode`` values ``data/v1/getSUV`` takes, one or a list, in either case.

``docs/upstream/apidocs/comtrade.json`` words them "Allowed values (case-insensitive): M, X.
Omit to not filter.", and upstream answered ``RX``, a flow of the packaged list, with HTTP 200
and no row (``docs/upstream/OBSERVED.md``, "``getSUV`` answers a month and an unlisted flow with
no row"), so ``get_suv`` refuses every other flow before the call.
"""


def _check_years(value: Codes | None, operation: str, answered: str = "") -> None:
    """Refuse the first month of ``value``: ``operation`` takes years alone.

    The spec words the ``period`` of ``data/v1/getSUV`` and of ``data/v1/getTradeMatrix`` "Year
    should be 4 digit year". ``answered`` closes the first sentence with what upstream answered a
    month, where that is recorded: ``getSUV`` answered one with ``M`` with HTTP 200 and no row
    (``docs/upstream/OBSERVED.md``, "``getSUV`` answers a month and an unlisted flow with no
    row"). ``_check_period`` checked each period's shape before.
    """
    if value is None:
        return
    for member in map(str, _members("period", value)):
        if len(member) == 6:
            raise _refused(
                f"period {member!r} is a month, and UN Comtrade's {operation} takes years"
                f"{answered}",
                f"Ask for the year, {member[:4]!r}, with freq_code 'A'.",
            )


def _check_flow(
    value: TextCodes | None, listed: Sequence[str], operation: str, answered: str = ""
) -> None:
    """Refuse the first flow of ``value`` that ``operation`` does not list, in either case.

    ``answered`` closes the first sentence with what upstream answered another flow, where that
    is recorded.
    """
    if value is None:
        return
    for member in _members("flow_code", value):
        if str(member).upper() not in listed:
            raise _refused(
                f"flow_code {member!r} is not a flow of UN Comtrade's {operation}, which lists "
                f"{' and '.join(map(repr, listed))}{answered}",
                "Leave flow_code out for both.",
            )


def _check_unit(value: str | None) -> None:
    """Refuse a ``qty_unit_code`` that is not one code of the packaged ``qtyUnitCode`` list.

    The spec words every other query parameter of ``data/v1/getSUV`` "Multi value input should
    be in the form of csv" and this one "Quantity Unit Code" alone.
    """
    if value is None:
        return
    held: object = value  # a caller outside the types, a list among them, reaches this check
    if isinstance(held, list | tuple) or (isinstance(held, str) and "," in held):
        raise _refused(
            f"qty_unit_code takes one quantity unit, not a list: {held!r}",
            "Leave qty_unit_code out for every unit of a product.",
        )
    _check_list("qty_unit_code", value, "qtyUnitCode")


def validate_suv(
    type_code: str,
    freq_code: str,
    cl_code: str,
    *,
    period: Codes | None = None,
    cmd_code: TextCodes | None = None,
    flow_code: TextCodes | None = None,
    qty_unit_code: str | None = None,
) -> dict[str, Any]:
    """Check the arguments of a ``data/v1/getSUV`` call before anything is sent.

    ``validate_get``'s checks for the parameters the two share, ``period`` at most
    ``MAX_PERIODS`` periods, one call's, though no recording shows ``getSUV`` refusing a 13th
    (https://github.com/xippios/sdk-comtrade/issues/132), except that a month is refused with
    either ``freq_code``, that ``flow_code`` takes ``SUV_FLOW_CODES`` alone and that ``"ALL"`` is
    refused by shape, as by every task but ``count_data`` and ``get_data``. A year with
    ``freq_code`` ``"M"`` is refused as by every task, though no recording shows what ``getSUV``
    answers to it (https://github.com/xippios/sdk-comtrade/issues/128). No HS edition is refused:
    the spec lists ``"H0"`` to ``"H6"`` here, and no recording shows ``getSUV`` answering one.
    ``qty_unit_code`` is one code of the packaged list. Values are never rewritten, and the first
    problem ends the checks.

    Returns:
        The arguments that are set, under the task's parameter names, in signature order.

    Raises:
        UnknownCode: A code that its packaged list lacks (conventions §5).
        InvalidRequestError: Any other first problem, and that nothing was sent.
    """
    _check_list("type_code", type_code, "typeCode")
    _check_list("freq_code", freq_code, "freqCode")
    _check_list("cl_code", cl_code, "clCode")
    _check_period(period, unasked="data/v1/getSUV")
    _check_years(period, "data/v1/getSUV", ": it answered a month with no row")
    _check_frequency(freq_code, period)
    _check_cmd_code(cmd_code, cl_code)
    _check_flow(flow_code, SUV_FLOW_CODES, "data/v1/getSUV", " and answered another with no row")
    _check_unit(qty_unit_code)
    return _set(
        type_code=type_code,
        freq_code=freq_code,
        cl_code=cl_code,
        period=period,
        cmd_code=cmd_code,
        flow_code=flow_code,
        qty_unit_code=qty_unit_code,
    )


TRADE_MATRIX_FREQ_CODE = "A"
"""The one ``freqCode`` that the spec of ``data/v1/getTradeMatrix`` lists: it is annual. No
recording shows its answer to ``M``."""

TRADE_MATRIX_CL_CODE = "TM"
"""The one ``clCode`` that the spec of ``data/v1/getTradeMatrix`` lists, "only TM (for trade
matrix)", and the one ``get_trade_matrix`` takes. Upstream answered ``HS`` there too, with the
rows of ``data/v1/get`` in ``HS`` (``docs/upstream/OBSERVED.md``, "``getTradeMatrix`` answers
``HS``, which its document does not list"), which ``get_data`` answers."""

TRADE_MATRIX_FLOW_CODES: tuple[str, ...] = ("M", "X")
"""The ``flowCode`` values ``data/v1/getTradeMatrix`` takes, one or a list, in either case: the
spec's "Allowed values (case-insensitive): M, X". No recording shows its answer to another."""


def _check_one_listed(argument: str, value: str, listed: str, rest: str) -> None:
    """Refuse a ``value`` other than ``listed``, the one that the trade matrix's spec lists."""
    if value != listed:
        raise _refused(
            f"{argument} {value!r} is not {listed!r}, the one that UN Comtrade's "
            "data/v1/getTradeMatrix lists",
            rest,
        )


def validate_trade_matrix(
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
) -> dict[str, Any]:
    """Check the arguments of a ``data/v1/getTradeMatrix`` call before anything is sent.

    ``validate_get``'s checks for the parameters the two share, except that ``freq_code``,
    ``cl_code`` and ``flow_code`` take what the spec lists here, ``TRADE_MATRIX_FREQ_CODE``,
    ``TRADE_MATRIX_CL_CODE`` and ``TRADE_MATRIX_FLOW_CODES``, and that a month is refused, since
    the spec words ``period`` as a year. The spec backs these refusals, and no recording shows
    what ``getTradeMatrix`` answers to ``M``, to a month or to another flow, and it answered the
    one other classification asked, ``HS``. ``period`` takes at most ``MAX_PERIODS`` periods, one
    call's, and no recording shows its answer to a 13th either
    (https://github.com/xippios/sdk-comtrade/issues/132). A product code is checked by shape
    alone, that of ``S3``, which the spec names its classification ("Commodity code S3
    classification"), since upstream serves no classification file for ``TM``; ``"ALL"`` is
    refused by shape, as by every task but ``count_data`` and ``get_data``. Values are never
    rewritten, and the first problem ends the checks.

    Returns:
        The arguments that are set, under the task's parameter names, in signature order.

    Raises:
        UnknownCode: A code that its packaged list or table lacks (conventions §5).
        InvalidRequestError: Any other first problem, and that nothing was sent.
    """
    _check_list("type_code", type_code, "typeCode")
    _check_one_listed(
        "freq_code",
        freq_code,
        TRADE_MATRIX_FREQ_CODE,
        "The trade matrix is annual: ask for years.",
    )
    _check_one_listed(
        "cl_code",
        cl_code,
        TRADE_MATRIX_CL_CODE,
        f"get_data {over_mcp('get_data')} takes other classifications.",
    )
    _check_areas("reporter_code", reporter_code, "reporter")
    _check_period(period, unasked="data/v1/getTradeMatrix")
    _check_years(period, "data/v1/getTradeMatrix")
    _check_areas("partner_code", partner_code, "partner")
    _check_cmd_code(cmd_code, "S3")
    _check_flow(flow_code, TRADE_MATRIX_FLOW_CODES, "data/v1/getTradeMatrix")
    _check_list("aggregate_by", aggregate_by, "aggregateBy")
    return _set(
        type_code=type_code,
        freq_code=freq_code,
        cl_code=cl_code,
        reporter_code=reporter_code,
        period=period,
        partner_code=partner_code,
        cmd_code=cmd_code,
        flow_code=flow_code,
        aggregate_by=aggregate_by,
        include_desc=include_desc,
    )


MBS_SERIES_TYPES: tuple[str, ...] = (
    "T35.A.V.$",
    "T35.Q.V.$",
    "T35.M.V.$",
    "T38.A.CF.",
    "T38.Q.CF.",
    "T38.M.CF.",
)
"""The ``series_type`` values that the documents of both ``getMBS`` list, one per call.

A table, ``T35`` "Total trade - value" or ``T38`` "Conversion factors", and a frequency, ``A``,
``Q`` or ``M``, then the measurement and the currency. ``data/v1/getMBS`` was recorded answering
``T35.A.V.$`` and ``T38.A.CF.``, and ``public/v1/getMBS`` ``T35.A.V.$`` and ``T35.M.V.$``, and the
rows of ``T38.A.CF.`` in its answer to a query without ``series_type``. The rest is taken as the
documents list it, with no recording: the quarterly series and ``T38.M.CF.`` on both operations,
and ``T35.M.V.$`` on ``data/v1/getMBS``.
"""

MBS_PERIOD_TYPES: tuple[str, ...] = ("A", "Q", "M")
"""The ``period_type`` values that the documents of both ``getMBS`` list: "A Annual", "Q
Quarterly", "M Monthly". The MBS's own list, which holds ``Q`` where ``freqCode`` holds ``A``
and ``M`` alone. ``A`` was asked of both without ``series_type``, which ``data/v1/getMBS`` answered
with HTTP 404 and ``public/v1/getMBS`` with rows; no recording asks for ``Q`` or ``M``, nor for any
of the three beside a ``series_type``."""

MBS_TABLE_TYPES: tuple[str, ...] = ("T35", "T38")
"""The ``table_type`` values that the documents of both ``getMBS`` list; no recording asks for
one."""

_YEAR = re.compile(r"[0-9]{4}")
_NUMBER = re.compile(r"[0-9]+")


def _check_mbs_value(argument: str, value: object, listed: Sequence[str]) -> None:
    """Refuse a ``value`` that is not one of ``listed``, what the documents of ``getMBS`` list."""
    if value is not None and value not in listed:
        raise _refused(
            f"{argument} {value!r} is not one that UN Comtrade's getMBS lists",
            f"Ask for {_either(listed)}.",
        )


def _check_mbs_shape(argument: str, value: Codes | None, shape: re.Pattern[str], what: str) -> None:
    """Refuse the first member of ``value`` whose text is not of ``shape``, ``what`` in words."""
    if value is None:
        return
    for member in _members(argument, value):
        if isinstance(member, bool) or not shape.fullmatch(str(member)):
            raise _refused(f"{argument} {member!r} is not {what}")


def validate_mbs(
    *,
    series_type: str | None = None,
    year: Codes | None = None,
    country_code: Codes | None = None,
    period: Codes | None = None,
    period_type: str | None = None,
    table_type: str | None = None,
    keyed: bool,
) -> dict[str, Any]:
    """Check the arguments of a call of either ``getMBS`` before anything is sent.

    The parameters are the MBS's own, which the documents of ``data/v1/getMBS`` and
    ``public/v1/getMBS`` list alike, and their words back each refusal: ``series_type``,
    ``period_type`` and ``table_type`` take one value of their enums, ``year`` four digits and
    ``period`` years or months. With ``keyed``, ``series_type`` is required, as the document of
    ``data/v1/getMBS`` has it and as its recorded HTTP 404 shows. ``country_code`` is checked as
    a number alone, which it is on every row, and against no packaged list, since no document
    lists the countries of the MBS or gives them the codes of the reporters.

    What no document rules out is sent, and no recording shows its answer: a country that the
    MBS does not have, more than one ``year`` or ``period``, for which no document names a limit,
    and a ``period_type``, a ``table_type`` or a ``period`` of another table or frequency than
    ``series_type``. The one ``period`` recorded, June 2022, was asked of ``public/v1/getMBS``.
    Values are never rewritten, and the first problem ends the checks.

    Returns:
        The arguments that are set, under the task's parameter names, in signature order.

    Raises:
        InvalidRequestError: The first problem, and that nothing was sent.
    """
    if keyed and series_type is None:
        raise _refused(
            "get_mbs needs series_type, which UN Comtrade's data/v1/getMBS requires",
            f"get_mbs_preview {over_mcp('get_mbs_preview')} takes a query without it.",
        )
    _check_mbs_value("series_type", series_type, MBS_SERIES_TYPES)
    _check_mbs_shape("year", year, _YEAR, "a year of four digits (YYYY, e.g. '2022')")
    _check_mbs_shape(
        "country_code",
        country_code,
        _NUMBER,
        "a country's number, e.g. '842' for the United States",
    )
    _check_period(period, max_periods=None)
    _check_mbs_value("period_type", period_type, MBS_PERIOD_TYPES)
    _check_mbs_value("table_type", table_type, MBS_TABLE_TYPES)
    return _set(
        series_type=series_type,
        year=year,
        country_code=country_code,
        period=period,
        period_type=period_type,
        table_type=table_type,
    )


TOOLS_FLOW_CODES: tuple[str, ...] = ("M", "X")
"""The ``flowCode`` values ``tools/v1/getBilateralData`` takes, one per call: the spec's enum.

``docs/upstream/apidocs/comtradeTools.json`` gives ``flowCode`` the enum ``M``/``X`` and
the description "Multi value input should be in the form of csv"; upstream refused
``M,X`` with HTTP 400 "The field flowCode is invalid"
(``tests/fixtures/get_bilateral_data/ch_us_2023_flow_code_m_x.json``), so one flow per
call. The packaged ``flowCode`` list holds the twelve flows of ``data/v1/get``.
"""

_UNBOUNDED = (
    "{task} needs reporter_code or partner_code, and cmd_code: UN Comtrade's Tools "
    "operations give no count to check a query's size before the call (countOnly "
    "answered 0 for a query of 48 rows), so the package bounds a query by its arguments; "
    "e.g. reporter_code='757', partner_code='0', cmd_code='TOTAL'"
)
"""The refusal of a Tools query that names neither area nor a product code.

``tests/fixtures/get_trade_balance/count_only_ch_world_2023.json`` (``count`` 0) and
``ch_world_2023_include_desc.json`` (48 rows); ``getBilateralData`` ignores ``countOnly``
(``tests/fixtures/get_bilateral_data/count_only_ch_us_exports_2023.json``).
"""


def _check_bounded(
    task: str, reporter_code: object, partner_code: object, cmd_code: object
) -> None:
    if (reporter_code is None and partner_code is None) or cmd_code is None:
        raise _refused(_UNBOUNDED.format(task=task))


def _check_tools_flow(value: str | None) -> None:
    if value is None:
        return
    if not isinstance(value, str) or "," in value:
        raise _refused(
            f"flow_code {value!r} must be one flow, 'M' or 'X': getBilateralData refuses "
            "several in one call (HTTP 400), so call it once per flow"
        )
    if value not in TOOLS_FLOW_CODES:
        raise _refused(
            f"flow_code {value!r} is not a flowCode getBilateralData takes: it takes "
            f"{' or '.join(repr(code) for code in TOOLS_FLOW_CODES)}"
        )


def validate_trade_balance(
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
) -> dict[str, Any]:
    """Check the arguments of a ``tools/v1/getTradeBalance`` call before anything is sent.

    ``validate_get``'s checks for the parameters the two share, the same packaged lists:
    the Tools spec lists the same ``typeCode``, ``freqCode``, ``customsCode``,
    ``motCode``, ``aggregateBy`` and ``breakdownMode`` values; ``clCode`` is checked
    against the packaged list, reconciled by ``data/v1/get``'s recorded answers, not the
    Tools spec's enum. At most 12 periods: upstream refused 13 with HTTP 400
    (``tests/fixtures/get_trade_balance/ch_world_13_periods.json``). The query must name
    ``reporter_code`` or ``partner_code``, and ``cmd_code``, since upstream gives no count
    to check its size first (``_UNBOUNDED``), and that is checked first. Values are never
    rewritten, and the first problem ends the checks.

    Returns:
        The arguments that are set, under the task's parameter names, in signature order.

    Raises:
        UnknownCode: A code that its packaged list or table lacks (conventions §5).
        InvalidRequestError: Any other first problem, and that nothing was sent.
    """
    _check_bounded("get_trade_balance", reporter_code, partner_code, cmd_code)
    _check_list("type_code", type_code, "typeCode")
    _check_list("freq_code", freq_code, "freqCode")
    _check_cl_code(cl_code, TOOLS_CL_CODES)
    _check_areas("reporter_code", reporter_code, "reporter")
    _check_period(period)
    _check_frequency(freq_code, period)
    _check_areas("partner_code", partner_code, "partner")
    _check_areas("partner2_code", partner2_code, "partner")
    _check_cmd_code(cmd_code, cl_code)
    _check_list("customs_code", customs_code, "customsCode")
    _check_list("mot_code", mot_code, "motCode")
    _check_list("aggregate_by", aggregate_by, "aggregateBy")
    _check_list("breakdown_mode", breakdown_mode, "breakdownMode")
    return _set(
        type_code=type_code,
        freq_code=freq_code,
        cl_code=cl_code,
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


def validate_bilateral_data(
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
) -> dict[str, Any]:
    """Check the arguments of a ``tools/v1/getBilateralData`` call before anything is sent.

    ``validate_get``'s checks for the parameters the two share, except that ``period``
    takes more than 12 values (13 answered 13 rows,
    ``tests/fixtures/get_bilateral_data/ch_us_exports_13_periods.json``) and
    ``flow_code`` is one of ``TOOLS_FLOW_CODES``. The query must name ``reporter_code`` or
    ``partner_code``, and ``cmd_code``, since upstream gives no count to check its size
    first (``_UNBOUNDED``), and that is checked first. Values are never rewritten, and the
    first problem ends the checks.

    Returns:
        The arguments that are set, under the task's parameter names, in signature order.

    Raises:
        UnknownCode: A reporter or partner code the packaged table lacks (conventions §5).
        InvalidRequestError: Any other first problem, and that nothing was sent.
    """
    _check_bounded("get_bilateral_data", reporter_code, partner_code, cmd_code)
    _check_list("type_code", type_code, "typeCode")
    _check_list("freq_code", freq_code, "freqCode")
    _check_cl_code(cl_code, TOOLS_CL_CODES)
    _check_areas("reporter_code", reporter_code, "reporter")
    _check_period(period, max_periods=None)
    _check_frequency(freq_code, period)
    _check_areas("partner_code", partner_code, "partner")
    _check_cmd_code(cmd_code, cl_code)
    _check_tools_flow(flow_code)
    return _set(
        type_code=type_code,
        freq_code=freq_code,
        cl_code=cl_code,
        reporter_code=reporter_code,
        period=period,
        partner_code=partner_code,
        cmd_code=cmd_code,
        flow_code=flow_code,
        include_desc=include_desc,
    )


_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


def _check_day(argument: str, value: str | None) -> None:
    if value is None:
        return
    try:
        valid = bool(_DAY.fullmatch(value)) and bool(date.fromisoformat(value))
    except ValueError:
        valid = False
    if not valid:
        raise _refused(f"{argument} {value!r} is not a day as YYYY-MM-DD, e.g. '2024-01-31'")


def validate_datasets(
    type_code: str,
    freq_code: str,
    cl_code: str,
    *,
    reporter_code: Codes | None = None,
    period: Codes | None = None,
    published_date_from: str | None = None,
    published_date_to: str | None = None,
) -> dict[str, Any]:
    """Check the arguments of ``getDa``, ``getMetadata``, ``getDaTariffline`` or a twin.

    The keyless twins are ``public/v1/getMetadata``, ``public/v1/getDA`` and
    ``public/v1/getDATariffline``, which take no publication dates.

    The same checks as ``validate_get`` for the parameters the two share with it, except
    that ``period`` takes more than 12 values (``getDa`` answered 13,
    ``tests/fixtures/get_da/ch_13_periods.json``); the publication dates are checked as
    ``YYYY-MM-DD`` days. Values are never rewritten, and the first problem ends the checks.

    Returns:
        The arguments that are set, under the task's parameter names, in signature order.

    Raises:
        UnknownCode: A code that its packaged list or table lacks, naming the list, its
            fetch date and the closest codes (conventions §5); an ``InvalidRequestError``.
        InvalidRequestError: Any other first problem, and that nothing was sent.
    """
    _check_list("type_code", type_code, "typeCode")
    _check_list("freq_code", freq_code, "freqCode")
    _check_list("cl_code", cl_code, "clCode")
    _check_areas("reporter_code", reporter_code, "reporter")
    _check_period(period, max_periods=None)
    _check_frequency(freq_code, period)
    _check_day("published_date_from", published_date_from)
    _check_day("published_date_to", published_date_to)
    return _set(
        type_code=type_code,
        freq_code=freq_code,
        cl_code=cl_code,
        reporter_code=reporter_code,
        period=period,
        published_date_from=published_date_from,
        published_date_to=published_date_to,
    )


PREVIEW_PER_CALL = 1
"""The periods and the product codes a preview takes per call: "Limited to 500 records and 1
single period and product per call" (``docs/upstream/help/subscriptions.md``), and the spec
of ``public/v1/preview`` says "Maximum 1 period for preview" and "Maximum 1 commodity code
for preview"."""


def _check_one(argument: str, value: Codes | None, what: str, keyed: str) -> None:
    """Refuse a second period or product code: a preview takes ``PREVIEW_PER_CALL``.

    The refusal names ``keyed``, the task of the preview's own operation with the key, and
    its MCP tool (conventions §8).
    """
    if value is None:
        return
    members = _members(argument, value)
    if len(members) > PREVIEW_PER_CALL:
        raise _refused(
            f"{argument} lists {len(members)} {what}s; UN Comtrade's preview takes one a call",
            f"Call it once for each {what}, or call {keyed} {over_mcp(keyed)} with the key.",
        )


def validate_preview(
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
    keyed: str,
) -> dict[str, Any]:
    """Check the arguments of a ``public/v1/preview`` or ``previewTariffline`` call.

    ``validate_get``'s checks for the parameters they share, except that ``period`` and
    ``cmd_code`` take one value each, ``PREVIEW_PER_CALL``, the refusal of a second naming
    ``keyed``, the task that asks the preview's operation with the key, ``"get_data"`` or
    ``"get_tariffline_data"``, and that an HS edition, ``"H0"`` to ``"H6"``, is not refused:
    ``data/v1/get`` answered each with HTTP 500 where a reporter used it ("An HS edition
    answers HTTP 500 where a reporter used it"), but no recording shows a preview answering
    one, and the spec of both previews lists all seven. ``"ALL"``
    is refused by shape, as every task but ``count_data`` and ``get_data`` refuses it, since
    only ``data/v1/get`` was recorded answering it ("``cmdCode=ALL`` counts more than
    ``TOTAL``"). Product codes are checked by shape; no classification file is fetched, since
    a preview spends no call of the key's quota. Values are never rewritten, and the first
    problem ends the checks.

    Returns:
        The arguments that are set, under the task's parameter names, in signature order.

    Raises:
        UnknownCode: A code that its packaged list or table lacks (conventions §5).
        InvalidRequestError: Any other first problem, and that nothing was sent.
    """
    _check_list("type_code", type_code, "typeCode")
    _check_list("freq_code", freq_code, "freqCode")
    _check_list("cl_code", cl_code, "clCode")
    _check_areas("reporter_code", reporter_code, "reporter")
    _check_period(period, max_periods=None)
    _check_one("period", period, "period", keyed)
    _check_frequency(freq_code, period)
    _check_areas("partner_code", partner_code, "partner")
    _check_areas("partner2_code", partner2_code, "partner")
    _check_cmd_code(cmd_code, cl_code)
    _check_one("cmd_code", cmd_code, "product code", keyed)
    _check_list("flow_code", flow_code, "flowCode")
    _check_list("customs_code", customs_code, "customsCode")
    _check_list("mot_code", mot_code, "motCode")
    return _set(
        type_code=type_code,
        freq_code=freq_code,
        cl_code=cl_code,
        reporter_code=reporter_code,
        period=period,
        partner_code=partner_code,
        partner2_code=partner2_code,
        cmd_code=cmd_code,
        flow_code=flow_code,
        customs_code=customs_code,
        mot_code=mot_code,
    )


RECENT = "recent"
"""The one word ``getWorldShare``'s ``period`` takes besides periods (``public.json``).

Its pattern, ``^((\\d{4}|\\d{6})(,(\\d{4}|\\d{6}))*$|recent\\b)``, ends the word with
``\\b`` and no ``$``, so it would pass ``recent,2023``; the description reads
"comma-separated, or 'recent'". The package refuses the word before the call, since upstream
answered it with HTTP 500 on every try (``UNANSWERED_PERIODS``), and a period in a list is a
year or a month.
"""


def validate_world_share(
    type_code: str,
    freq_code: str,
    *,
    reporter_code: Codes | None = None,
    period: Codes | None = None,
) -> dict[str, Any]:
    """Check the arguments of a ``public/v1/getWorldShare`` call before anything is sent.

    ``type_code`` and ``freq_code`` against the packaged lists; ``reporter_code`` against
    ``Reporters.json``, each code of a list; ``period`` by shape, each a year or a month
    as ``validate_get`` checks them, any number of them (the spec states no limit), never
    ``RECENT``, which ``UNANSWERED_PERIODS`` refuses. Values are never rewritten, and the
    first problem ends the checks.

    Returns:
        The arguments that are set, under the task's parameter names, in signature order.

    Raises:
        UnknownCode: A code that its packaged list or table lacks, naming the list, its
            fetch date and the closest codes (conventions §5); an ``InvalidRequestError``.
        InvalidRequestError: Any other first problem, and that nothing was sent.
    """
    if WORLD_SHARE_CUT is not None and reporter_code is None and period is None:
        raise _refused(
            "get_world_share needs reporter_code or period: UN Comtrade cuts its answer for "
            f"every reporter and every period at {WORLD_SHARE_CUT} rows",
            "Name a period for every reporter, e.g. period='2023', or a reporter for every "
            "period, e.g. reporter_code='757'.",
        )
    _check_list("type_code", type_code, "typeCode")
    _check_list("freq_code", freq_code, "freqCode")
    _check_areas("reporter_code", reporter_code, "reporter")
    if isinstance(period, str) and period in UNANSWERED_PERIODS:
        raise _refused(
            f"period {period!r} is answered with HTTP 500 by UN Comtrade's public/v1/getWorldShare",
            "Name the periods, e.g. '2023', or leave period out for every period.",
        )
    _check_period(period, max_periods=None)
    _check_frequency(freq_code, period)
    return _set(
        type_code=type_code, freq_code=freq_code, reporter_code=reporter_code, period=period
    )


def classification_files() -> tuple[str, ...]:
    """The ``clCode`` values with a classification file ``<clCode>.json`` upstream.

    The ``cmd:<clCode>`` categories of ``ListofReferences.json``: the packaged ``clCode``
    list without the values added from the spec, ``CL_CODES_FROM_SPEC``, for which
    upstream serves no file.
    """
    return tuple(
        str(record["clCode"])
        for record in CL_CODES.packaged.records
        if record["clCode"] not in CL_CODES_FROM_SPEC
    )


_FILES = (
    "list_classifications lists the classifications, the categories cmd:<clCode>, "
    f"{over_mcp('list_classifications')}."
)
"""``UnknownCode``'s reason for a classification the packaged ``clCode`` list lacks."""


def validate_classification_file(cl_code: str) -> dict[str, Any]:
    """Check that ``cl_code`` names a classification file before it is fetched.

    Core's check of the packaged ``clCode`` list first, then the values of the list that
    upstream serves no file for, ``CL_CODES_FROM_SPEC``.

    Returns:
        ``{"cl_code": cl_code}``, the arguments under the task's parameter names.

    Raises:
        UnknownCode: ``cl_code`` is no value of the packaged ``clCode`` list.
        InvalidRequestError: ``cl_code`` has no file, naming the classifications that do.
    """
    CL_CODES.check("cl_code", cl_code, reason=_FILES)
    if cl_code in CL_CODES_FROM_SPEC:
        raise _refused(
            f"cl_code {cl_code!r} has no classification file at UN Comtrade",
            f"The classifications with a file: {', '.join(classification_files())}.",
        )
    return {"cl_code": cl_code}


def validate_code_list(param: str) -> dict[str, Any]:
    """Check that ``param`` names a packaged list before it is read.

    Returns:
        ``{"param": param}``, the arguments under the task's parameter names.

    Raises:
        InvalidRequestError: Naming the closest lists by core's ``closest`` and every one
            the package carries.
    """
    if param not in PACKAGED_LISTS:
        rest = f"It carries: {', '.join(PACKAGED_LISTS)}."
        near = closest(param, {name: name for name in PACKAGED_LISTS})
        if near:
            rest = f"Did you mean {', '.join(name for name, _ in near)}? {rest}"
        raise _refused(f"param {param!r} is not a list the package carries", rest)
    return {"param": param}


_CATEGORY = (
    "The package answers from its copy of UN Comtrade's index of the reference files. "
    f"list_classifications lists every category {over_mcp('list_classifications')}."
)
"""``UnknownCode``'s reason for a category the packaged ``ListofReferences.json`` lacks."""


def validate_reference_category(category: str | None) -> dict[str, Any]:
    """Check that ``category`` is a category of the packaged ``ListofReferences.json``.

    Returns:
        ``{"category": category}``, or ``{}`` for ``None``, which keeps every row.

    Raises:
        UnknownCode: Naming the index, its fetch date and the closest categories.
    """
    if category is None:
        return {}
    CATEGORIES.check("category", category, reason=_CATEGORY)
    return {"category": category}
