"""Refresh the packaged reference data from upstream (``/refresh-reference-data``).

The script declares UN Comtrade's fifteen packaged lists and tables in one ``Lists``,
``LISTS``, and hands it to core's ``run`` (sdk-core ADR-0062), which fetches every list
through the declared fetch, the package's client with one attempt per request, each
counted, then writes each to ``reference/<name>.json`` with ``PackagedList.write``
(conventions §3, sdk-core ADR-0041) and the provenance rows of ``reference/README.md`` with
the origins of ``ORIGINS``, and no ``enums.py``, since no list declares an enum. Each file
holds the list's name, the upstream operation it came from, the UTC time of the fetch to the
second, upstream's records under upstream's field names and a ``note`` with its provenance
in words. The time is the ``retrieved_at`` the wrapper returns: a file the client's cache
answers, as it answers ``ListofReferences.json`` for the table after the ``clCode`` list
fetched it, carries the time its entry was stored, when it was fetched (conventions §4). A
list's record holds the value under the upstream parameter's name and, beside it, the
fields upstream gives the value a text in (``text``; ``qtyAbbr`` and ``qtyDescription``;
``variable`` and ``description``), under upstream's names; a value without one is a record
of one field. Every record is checked against its list's model, ``params.PACKAGED_LISTS``,
and every value of a reference file's rows against the row served: a row that the row model
does not read, a key that it does not know, or a value that it gives back otherwise, a
padded text stripped or a date cut say, stops the script before it writes. The four flags
that ``TradeDataItems.json`` serves as text are the exception, declared in ``READ_AS_FLAGS``.
What the fetches declare is UN Comtrade's:

- ``LISTS_FROM_FILES`` come from UN Comtrade's public reference files, fetched through the
  layer-1 wrapper ``api.reference_rows`` (no key needed or sent): the ``id`` and ``text`` of
  ``tradeRegimes.json``, ``ModeOfTransportCodes.json``, ``CustomsCodes.json``,
  ``ModeOfSupply.json`` and ``Frequency.json``, the ``qtyCode`` values of
  ``QuantityUnits.json`` (the codes ``qtyUnitCode`` carries) with their ``qtyAbbr`` and
  ``qtyDescription``, and the ``clCode`` values as the ``cmd:<clCode>`` categories of
  ``ListofReferences.json`` with their ``variable`` and ``description``.
- ``TABLES`` are reference files that are tables rather than value lists:
  ``Reporters.json``, ``partnerAreas.json``, ``TradeDataItems.json``,
  ``ListofReferences.json`` (the index of the reference files) and
  ``country_area_code_iso.json``. The last is not in ``ListofReferences.json``; it is the
  table the official ``comtradeapicall`` package (1.3.2, ``convertCountryIso3ToCode``)
  reads to map ISO alpha-3 codes to UN Comtrade's. Each row is parsed with its row model
  (``params.PACKAGED_TABLES``) and written by ``dump_upstream``, with the keys upstream
  sent and no other: a key upstream leaves out of a row stays out.
- ``SUPPLEMENTS`` reconcile two of those with the spec, where the two disagree. The
  values the spec documents for ``flowCode`` are all added (``MIF`` and ``XIF`` are
  missing from ``tradeRegimes.json``). For ``clCode``, a value of the spec's enum is added
  only when a recorded answer shows upstream accepting it, and any value a recorded
  answer shows refused is left out. ``EVIDENCE`` names those recordings, and the list's
  ``note`` names each exception, one sentence per value: the decision and what the
  recordings showed, rows, no row, a refusal or HTTP 500, with each status and count.
- ``WITHIN_ENUM`` cuts ``freqCode`` to the values of the spec's enum of the same name,
  ``A`` and ``M``, which every task takes: a value that ``Frequency.json`` holds no row of
  stops the script before it writes, and a row whose id the enum does not list, ``Q``, is
  left out, the list's ``note`` naming it with its text, one sentence per row. The ``note``
  of a list that is cut and reconciled holds both, the rows left out before the exceptions.
- ``SPEC_LISTS`` have no reference file. They are read from the snapshot of the spec,
  ``docs/upstream/apidocs/comtrade.json``, operation ``get``: the ``typeCode`` and
  ``breakdownMode`` enums and the names ``aggregateBy``'s description lists, each value
  alone. A label names a code in upstream's own words, from upstream's own list (sdk-core
  ``docs/conventions.md``, §14, sentence 3), and a parameter's description is none, so no
  value of these lists carries words, though ``typeCode``'s description words its two.
  Their ``endpoint`` is the URL path upstream serves the spec at, their ``fetched`` the
  snapshot's, from ``docs/upstream/FETCHED.md``.

UN Comtrade reports no quota in a header: its ``x-ratelimit-*`` headers describe the
per-second pace, not the daily 500, so ``quota_header`` is ``None``. Run from the
repository root; no API key is needed or sent::

    uv run python scripts/refresh_reference.py                  # fetch every list
    uv run python scripts/refresh_reference.py --only motCode   # one list, the rest kept
    uv run python scripts/refresh_reference.py --render-only    # no request

A run sends eleven requests, one per reference file, ``Frequency.json`` among them, the
client's cache answering the ``ListofReferences`` table from the ``clCode`` list's fetch;
the three spec lists send none.
"""

import functools
import json
import re
from collections.abc import Callable, Coroutine, Sequence
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import Any

from xippios.core import PackagedList, UpstreamModel, parse, sync
from xippios.core.refresh import Listed, Lists, run

from xippios.comtrade import api
from xippios.comtrade._client import SOURCE, client
from xippios.comtrade.models import QuantityUnit, Reference, ReferenceCode, TradeDataItem
from xippios.comtrade.params import (
    PACKAGE,
    PACKAGED_LISTS,
    PACKAGED_TABLES,
    UNANSWERED_CL_CODES,
)

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "docs/upstream/apidocs/comtrade.json"
SPEC_NAME = "apidocs/comtrade.json"
SPEC_ENDPOINT = "files/v1/app/apim/comtrade.json"
"""The URL path upstream serves the spec at: ``endpoint`` of the lists read from it."""
FETCHED = ROOT / "docs/upstream/FETCHED.md"
FILES = "files/v1/app/reference/"
OPERATION = "/get/{typeCode}/{freqCode}/{clCode}"
FIXTURES = ROOT / "tests/fixtures/get"

Records = list[dict[str, str]]
"""A list's records: the value under the parameter's name, upstream's text fields beside it."""

Fetcher = Callable[[], Coroutine[Any, Any, tuple[Records, datetime]]]
"""An async fetcher of a list's records through ``api/``, with the file's ``retrieved_at``."""


READ_AS_FLAGS: dict[type[UpstreamModel], frozenset[str]] = {
    TradeDataItem: frozenset(
        {
            "isInDataAPICommodity",
            "isInDataAPIServices",
            "isInBulkFileFinal",
            "isInBulkFileTariffline",
        }
    ),
}
"""The fields that a row model reads into another form by design: a flag served as text.

``TradeDataItems.json`` serves ``"True"`` and ``"False"``
(``docs/upstream/reference/TradeDataItems.json``), and the packaged table holds the booleans
that ``TradeDataItem`` reads. A flag in any other spelling stops the script.
"""


def _changed(model: type[UpstreamModel], row: dict[str, Any], record: dict[str, Any]) -> list[str]:
    """The keys of ``record``, the row's dump by ``model``, whose value is not the one served.

    Both are compared as the JSON that a packaged file holds, so ``1`` is not ``true``, nor
    ``"4"`` the number ``4``. A flag of ``READ_AS_FLAGS`` may be served as its text.
    """
    flags = READ_AS_FLAGS.get(model, frozenset())
    return [
        key
        for key, value in record.items()
        if json.dumps(row[key]) != json.dumps(value)
        and not (key in flags and row[key] == str(value))
    ]


async def _rows[M: UpstreamModel](
    file: str, model: type[M]
) -> tuple[list[tuple[M, dict[str, Any]]], datetime]:
    """The rows of the reference file ``file`` and when the file was retrieved.

    Each row comes as ``model`` and as the record it is written as, the model's dump of the
    keys upstream sent.

    Raises:
        SystemExit: The model does not know a key of a row, or changed a value. The message
            names the row and the keys and no value: the nightly run fetches through here too,
            and its log is public (conventions §10).
    """
    answer = await api.reference_rows(file)
    rows: list[tuple[M, dict[str, Any]]] = []
    for position, row in enumerate(answer.payload, start=1):
        parsed = parse(model, row, source=SOURCE, endpoint=f"{FILES}{file}")
        dumped = parsed.dump_upstream()
        if unknown := sorted(set(row) - set(dumped)):
            raise SystemExit(f"{file}: keys {unknown} are not in {model.__name__}")
        record = {key: value for key, value in dumped.items() if key in row}
        if changed := _changed(model, row, record):
            raise SystemExit(
                f"{file}: {model.__name__} changes the value of {changed} in row {position} of "
                f"{len(answer.payload)}"
            )
        rows.append((parsed, record))
    return rows, answer.retrieved_at


async def _coded(file: str, name: str) -> tuple[Records, datetime]:
    """The ``id`` of each row of ``file`` under the name ``name``, with its ``text``."""
    rows, retrieved_at = await _rows(file, ReferenceCode)
    return [{name: row.id, "text": row.text} for row, _ in rows], retrieved_at


async def _cl_codes() -> tuple[Records, datetime]:
    prefix = "cmd:"
    references, retrieved_at = await _rows("ListofReferences.json", Reference)
    records = [
        {
            "clCode": ref.category.removeprefix(prefix),
            "variable": ref.variable,
            "description": ref.description,
        }
        for ref, _ in references
        if ref.category.startswith(prefix)
    ]
    return records, retrieved_at


async def _qty_codes() -> tuple[Records, datetime]:
    units, retrieved_at = await _rows("QuantityUnits.json", QuantityUnit)
    records = [
        {
            "qtyUnitCode": str(unit.qty_code),
            "qtyAbbr": unit.qty_abbr,
            "qtyDescription": unit.qty_description,
        }
        for unit, _ in units
    ]
    return records, retrieved_at


LISTS_FROM_FILES: dict[str, tuple[str, str, Fetcher]] = {
    "clCode": (
        "ListofReferences.json",
        "The cmd:<clCode> categories of ListofReferences.json with their variable and "
        "description (neither for a value added from the spec)",
        _cl_codes,
    ),
    "flowCode": (
        "tradeRegimes.json",
        "The ids of tradeRegimes.json with their text (none for a value added from the spec)",
        lambda: _coded("tradeRegimes.json", "flowCode"),
    ),
    "customsCode": (
        "CustomsCodes.json",
        "The ids of CustomsCodes.json with their text",
        lambda: _coded("CustomsCodes.json", "customsCode"),
    ),
    "motCode": (
        "ModeOfTransportCodes.json",
        "The ids of ModeOfTransportCodes.json with their text",
        lambda: _coded("ModeOfTransportCodes.json", "motCode"),
    ),
    "mosCode": (
        "ModeOfSupply.json",
        "The ids of ModeOfSupply.json with their text, of which mosCode takes '0' alone: "
        "data/v1/get, which takes mosCode though the spec does not list it, refused "
        "'Mode 1' (HTTP 400, tests/fixtures/get/count_services_eb10_mos_code_mode_1.json) "
        "and filtered by '0' to '4' (count_services_eb10_mos_code_0.json to "
        "count_services_eb10_mos_code_4.json, HTTP 200), so mos_code of count_data and "
        "get_data takes '0' to '4'; trade rows carry it as mos_code",
        lambda: _coded("ModeOfSupply.json", "mosCode"),
    ),
    "qtyUnitCode": (
        "QuantityUnits.json",
        "The qtyCode values of QuantityUnits.json with their qtyAbbr and qtyDescription, the "
        "codes qtyUnitCode and altQtyUnitCode carry on trade rows",
        _qty_codes,
    ),
    "freqCode": (
        "Frequency.json",
        "The ids of Frequency.json that the freqCode enum of "
        f"docs/upstream/{SPEC_NAME} (operation get) lists, with their text",
        lambda: _coded("Frequency.json", "freqCode"),
    ),
}
"""Lists from reference files: name to (the file, what the list is, fetcher through ``api/``).

What the list is opens its packaged file's ``note``.
"""

TABLES: dict[str, str] = {
    "Reporters": "Reporters.json",
    "partnerAreas": "partnerAreas.json",
    "country_area_code_iso": "country_area_code_iso.json",
    "TradeDataItems": "TradeDataItems.json",
    "ListofReferences": "ListofReferences.json",
}
"""Tables from reference files: name of the packaged list (``params.PACKAGED_TABLES``) to file."""

TABLE_NOTES: dict[str, str] = {
    "country_area_code_iso": (
        "Not in ListofReferences.json: the table the official comtradeapicall package "
        "(1.3.2, convertCountryIso3ToCode) reads to map ISO alpha-3 codes to UN Comtrade's."
    ),
}
"""A table's provenance in words, where its file alone does not say it."""


def _parameter(spec: dict[str, Any], name: str) -> dict[str, Any]:
    for parameter in spec["paths"][OPERATION]["get"]["parameters"]:
        if parameter["name"] == name:
            return dict(parameter)
    raise SystemExit(f"{SPEC_NAME}: operation get has no parameter {name!r}")


def _enum(spec: dict[str, Any], name: str) -> list[str]:
    return [str(value) for value in _parameter(spec, name)["schema"]["enum"]]


def _enum_values(spec: dict[str, Any], name: str) -> tuple[str, Records]:
    """The enum of parameter ``name``, each value a record of one field, without words.

    No reference file of UN Comtrade's lists the parameter, and the wording of its
    description is no list of upstream's, so a value takes none.
    """
    records = [{name: value} for value in _enum(spec, name)]
    return f"the {name} enum, values alone: no reference file of UN Comtrade's lists them", records


def _aggregate_by(spec: dict[str, Any]) -> tuple[str, Records]:
    description = str(_parameter(spec, "aggregateBy")["description"])
    _, sep, names = description.partition("Comma-separated list of:")
    if not sep:
        raise SystemExit(f"{SPEC_NAME}: aggregateBy no longer lists its names: {description!r}")
    records = [{"aggregateBy": name.strip()} for name in names.split(",") if name.strip()]
    return "the names the aggregateBy description lists, without wording", records


SPEC_LISTS: dict[str, Callable[[dict[str, Any]], tuple[str, Records]]] = {
    "typeCode": lambda spec: _enum_values(spec, "typeCode"),
    "breakdownMode": lambda spec: _enum_values(spec, "breakdownMode"),
    "aggregateBy": _aggregate_by,
}
"""Lists from the spec snapshot, operation ``get``: name to its reader, which returns what
was read, in words for the ``note``, and the records."""


def _flow_codes(spec: dict[str, Any]) -> list[str]:
    description = str(_parameter(spec, "flowCode")["description"])
    match = re.search(r"Allowed values \(case-insensitive\): ([^.]+)\.", description)
    if match is None:
        raise SystemExit(f"{SPEC_NAME}: flowCode no longer lists its values: {description!r}")
    return [value.strip() for value in match.group(1).split(",") if value.strip()]


SUPPLEMENTS: dict[str, tuple[str, Callable[[dict[str, Any]], list[str]], bool]] = {
    "flowCode": (
        f"docs/upstream/{SPEC_NAME}, operation get, parameter flowCode, description",
        _flow_codes,
        True,
    ),
    "clCode": (
        f"docs/upstream/{SPEC_NAME}, operation get, parameter clCode, enum",
        lambda spec: _enum(spec, "clCode"),
        False,
    ),
}
"""Spec values reconciled with a reference-file list: (origin, reader, add unexercised ones)."""

WITHIN_ENUM: dict[str, str] = {
    "freqCode": f"the freqCode enum of docs/upstream/{SPEC_NAME} (operation get)",
}
"""Reference-file lists cut to the values of the spec's enum of their name: name to the enum.

``Frequency.json`` holds a row whose id the ``freqCode`` enum of no API document lists
("`Frequency.json` holds `Q`, which `getDA` refuses" in ``docs/upstream/OBSERVED.md``), so
the package offers ``A`` and ``M`` and the list's ``note`` names ``Q``, by the maintainer's
decision of 2026-11-27 (https://github.com/xippios/sdk-comtrade/issues/68).
"""


def _within_enum(name: str, file: str, records: Records) -> tuple[Records, list[str]]:
    """``records`` cut to the values of the spec's enum ``name``, and a sentence per row left out.

    Raises:
        SystemExit: A value of the enum has no row in ``file``, before anything is written:
            the reading follows the file's rows before the script runs again.
    """
    values = _enum(_spec(), name)
    held = {record[name] for record in records}
    if missing := [value for value in values if value not in held]:
        raise SystemExit(
            f"{file}: no row of {', '.join(missing)}, which {WITHIN_ENUM[name]} lists; "
            "nothing was written"
        )
    left_out = [
        f"{record[name]} ({record['text']}) left out: a row of {file} that the enum does not list."
        for record in records
        if record[name] not in values
    ]
    return [record for record in records if record[name] in values], left_out


EVIDENCE: dict[str, dict[str, tuple[str, ...]]] = {
    "flowCode": {
        "MIF": ("count_flow_code_mif.json", "count_flow_code_mif_four_reporters_2020.json"),
        "XIF": ("count_flow_code_xif.json", "count_flow_code_xif_four_reporters_2020.json"),
    },
    "clCode": {
        "BE": ("count_cl_code_be.json", "count_cl_code_be_four_reporters_2020.json"),
        "BE5": ("count_cl_code_be5.json",),
        "TM": ("count_cl_code_tm.json",),
        "HS": ("count_ch_exports_2023.json",),
        "H0": (
            "count_cl_code_h0.json",
            "count_cl_code_h0_1995.json",
            "count_cl_code_h0_ch_1995.json",
        ),
        "H1": ("count_cl_code_h1.json", "count_cl_code_h1_ch_2000.json"),
        "H2": ("count_cl_code_h2.json", "count_cl_code_h2_iq_2023.json"),
        "H3": ("count_cl_code_h3.json", "count_cl_code_h3_ch_2010.json"),
        "H4": ("count_cl_code_h4.json", "count_cl_code_h4_ch_2015.json"),
        "H5": ("count_cl_code_h5.json", "count_cl_code_h5_ch_2020.json"),
        "H6": (
            "count_cl_code_h6.json",
            "count_cl_code_h6_retried.json",
            "count_cl_code_h6_retried_later.json",
            "count_cl_code_h6_cmd_code_01.json",
            "count_cl_code_h6_usa.json",
            "count_cl_code_h6_tried_again.json",
        ),
        "S1": ("count_cl_code_s1.json", "count_cl_code_s1_ch_1970.json"),
        "S2": ("count_cl_code_s2.json", "count_cl_code_s2_ch_1980.json"),
        "S3": ("count_cl_code_s3.json", "count_cl_code_s3_ch_1990.json"),
        "EB": ("count_cl_code_eb.json", "count_cl_code_eb_four_reporters_2020.json"),
        "EB10S": ("count_cl_code_eb10s.json", "count_cl_code_eb10s_four_reporters_2020.json"),
        **{
            value: (f"count_cl_code_{value.lower()}.json",)
            for value in ("B4", "B5", "S4", "SS", "EB02", "EB10")
        },
    },
}
"""Recorded ``data/v1/get`` counts under ``tests/fixtures/get/`` that try one value.

Every ``clCode`` value has at least one: the fixture query (757, partner 0, 2023, exports,
``TOTAL``) with ``countOnly``; the EBOPS ones with ``typeCode`` S and the services total
their files document (``200``, or ``S`` for EB10S). Where that counted no row, a second
query in a year or for reporters that the value should have rows for: Switzerland in a year
of the edition, Iraq in 2023 for ``H2``, every reporter too in 1995 for ``H0``, and four reporters
in 2020 for ``BE``, ``EB``, ``EB10S``, ``MIF`` and ``XIF``. ``_verdict`` reads them.
"""

ROWS = "answered it with rows"
NO_ROW = "accepted it and counted no row, so it is unproven"
REFUSED = "refused it"
FAILED = "answered it with HTTP 500"
UNSETTLED = "answered without settling it"


def _verdict(name: str, value: str) -> tuple[str, str] | None:
    """What the recordings of ``value`` showed, and each cited with its status and count.

    A count above 0 shows the value answering with rows, whatever the other recordings
    say; else HTTP 400 shows it refused; else HTTP 500 shows it failing, and a ``clCode``
    of ``UNANSWERED_CL_CODES`` is refused before the call; else counts of 0 alone show it
    accepted with no row, which proves no value ("A code that upstream does not have
    counts 0" in ``docs/upstream/OBSERVED.md``). Any other status settles nothing.
    """
    fixtures = EVIDENCE.get(name, {}).get(value)
    if not fixtures:
        return None
    answers = []
    for fixture in fixtures:
        response = json.loads((FIXTURES / fixture).read_text(encoding="utf-8"))["response"]
        count = json.loads(response["body"])["count"] if response["status"] == 200 else None
        answers.append((fixture, response["status"], count))
    statuses = {status for _, status, _ in answers}
    if any(count for _, _, count in answers):
        outcome = ROWS
    elif 400 in statuses:
        outcome = REFUSED
    elif 500 in statuses:
        refused = name == "clCode" and value in UNANSWERED_CL_CODES
        outcome = (
            f"{FAILED}, so count_data and get_data refuse it before the call" if refused else FAILED
        )
    elif statuses == {200}:
        outcome = NO_ROW
    else:
        outcome = UNSETTLED
    cited = "; ".join(
        f"tests/fixtures/get/{fixture}, HTTP {status}"
        + ("" if count is None else f", count {count}")
        for fixture, status, count in answers
    )
    return outcome, cited


def _reconcile(name: str, base: list[str], spec: dict[str, Any]) -> tuple[list[str], list[str]]:
    """``base`` with the spec's extra values added or left out, refused ones removed.

    Returns the values and one sentence per exception, ``"<value> <decision>: <evidence>."``,
    the decision ``added``, ``left out``, ``removed`` or ``kept``.
    """
    origin, read, add_unexercised = SUPPLEMENTS[name]
    values = list(base)
    exceptions: list[str] = []
    for value in read(spec):
        if value in base:
            continue
        verdict = _verdict(name, value)
        accepted = verdict[0] in (ROWS, NO_ROW) if verdict else add_unexercised
        if accepted:
            values.append(value)
        seen = f"upstream {verdict[0]} ({verdict[1]})" if verdict else "not tried upstream"
        decision = "added" if accepted else "left out"
        exceptions.append(f"{value} {decision}: listed in {origin}; {seen}.")
    for value in base:
        verdict = _verdict(name, value)
        if verdict is None:
            continue
        refused = verdict[0] == REFUSED
        if refused:
            values.remove(value)
        decision = "removed" if refused else "kept"
        exceptions.append(
            f"{value} {decision}: in the reference file; upstream {verdict[0]} ({verdict[1]})."
        )
    return values, exceptions


def _snapshot_fetched() -> datetime:
    """When the spec snapshot was fetched, from its row in ``docs/upstream/FETCHED.md``.

    A bare date, as an older snapshot recorded it, reads as 00:00 UTC of that day.
    """
    match = re.search(
        rf"^\| {re.escape(SPEC_NAME)} \| \S+ \| (\d{{4}}-\d{{2}}-\d{{2}}(?:T[0-9:]+Z)?) \|",
        FETCHED.read_text(encoding="utf-8"),
        re.MULTILINE,
    )
    if match is None:
        raise SystemExit(f"{FETCHED} has no row for {SPEC_NAME}")
    text = match.group(1)
    if "T" in text:
        return datetime.fromisoformat(text).astimezone(UTC)
    return datetime.combine(date.fromisoformat(text), time(), UTC)


@functools.cache
def _spec() -> dict[str, Any]:
    """The spec snapshot, read once for every list a run fetches."""
    return dict(json.loads(SPEC.read_text(encoding="utf-8")))


def _value_list(
    name: str, endpoint: str, fetched: datetime, note: str, records: Records
) -> PackagedList:
    """The packaged list ``name``, each of its ``records`` read by its model in ``PACKAGED_LISTS``.

    Raises:
        SystemExit: The model does not give a record back as it is. The message names the
            record's position in the list and the keys and no value, as that of ``_rows`` does.
    """
    model = PACKAGED_LISTS[name]
    for position, record in enumerate(records, start=1):
        dumped = parse(model, record, source=SOURCE, endpoint=endpoint).dump_upstream()
        if unfit := [key for key, value in record.items() if dumped.get(key) != value]:
            raise SystemExit(
                f"{name}: record {position} of {len(records)} does not fit {model.__name__} "
                f"at {unfit}"
            )
    return PackagedList(param=name, endpoint=endpoint, fetched=fetched, note=note, records=records)


def from_file(name: str) -> PackagedList:
    """The reference-file list ``name``, fetched now and reconciled with the spec.

    ``fetched`` is the file's ``retrieved_at``. A list of ``WITHIN_ENUM`` keeps the rows of
    its enum's values alone. A value the reconciliation adds keeps its value alone, since the
    spec gives it no text; one it removes takes its record with it. The ``note`` holds a
    sentence for each row left out and one for each exception of the reconciliation.
    """
    file, what, fetch = LISTS_FROM_FILES[name]
    records, fetched = sync(fetch)()
    left_out: list[str] = []
    exceptions: list[str] = []
    if name in WITHIN_ENUM:
        records, left_out = _within_enum(name, file, records)
    if name in SUPPLEMENTS:
        values, exceptions = _reconcile(name, [record[name] for record in records], _spec())
        by_value = {record[name]: record for record in records}
        records = [by_value.get(value, {name: value}) for value in values]
        what = f"{what}, reconciled with {SUPPLEMENTS[name][0]}"
    note = " ".join([f"{what}.", *left_out, *exceptions])
    return _value_list(name, f"{FILES}{file}", fetched, note, records)


def from_spec(name: str) -> PackagedList:
    """The list ``name`` as the spec snapshot documents it, each value alone."""
    what, records = SPEC_LISTS[name](_spec())
    fetched = _snapshot_fetched()
    note = (
        f"Read from docs/upstream/{SPEC_NAME}, the snapshot of {SPEC_ENDPOINT} fetched "
        f"{fetched:%Y-%m-%d}: operation get, {what}."
    )
    return _value_list(name, SPEC_ENDPOINT, fetched, note, records)


def table(name: str) -> PackagedList:
    """The table ``name``, fetched now: upstream's rows with the keys and values upstream sent.

    The flags of ``READ_AS_FLAGS`` alone are written in another form. ``fetched`` is the
    file's ``retrieved_at``, the time its cache entry was stored where the client's cache
    answered.
    """
    file = TABLES[name]
    rows, fetched = sync(_rows)(file, PACKAGED_TABLES[name])
    return PackagedList(
        param=name,
        endpoint=f"{FILES}{file}",
        fetched=fetched,
        note=TABLE_NOTES.get(name),
        records=[record for _, record in rows],
    )


def _rows_of(text: str) -> Callable[[PackagedList], str]:
    """A table's origin, its row count read from the list as written."""
    return lambda packaged: text.format(rows=f"{len(packaged.records):,}")


ORIGINS: dict[str, str | Callable[[PackagedList], str]] = {
    "aggregateBy": (
        "`docs/upstream/apidocs/comtrade.json`, operation `get`, the names `aggregateBy`'s "
        "description lists, values alone (same snapshot)"
    ),
    "breakdownMode": (
        "`docs/upstream/apidocs/comtrade.json`, operation `get`, the `breakdownMode` enum, "
        'values alone: the description ("Breakdown mode to choose from") words none (same '
        "snapshot)"
    ),
    "clCode": (
        "the `cmd:<clCode>` categories of "
        "https://comtradeapi.un.org/files/v1/app/reference/ListofReferences.json with their "
        "`variable` and `description`, plus `BE` and `TM`, values alone, from the `clCode` "
        "enum of `docs/upstream/apidocs/comtrade.json` (operation `get`), which upstream "
        "accepted (`tests/fixtures/get/count_cl_code_be.json`, `count_cl_code_tm.json`); the "
        "enum's `BE5` left out, refused (`count_cl_code_be5.json`). Every other value rests "
        "on a recorded count too: the HS editions `H0` to `H6` answered HTTP 500 and stay, "
        "refused before the call by `count_data` and `get_data`, and `EB10S`, like `BE`, "
        "counted no row and stays unproven. Exceptions and evidence are in the file's `note`"
    ),
    "customsCode": (
        "`id` and `text` of https://comtradeapi.un.org/files/v1/app/reference/CustomsCodes.json"
    ),
    "flowCode": (
        "`id` and `text` of https://comtradeapi.un.org/files/v1/app/reference/tradeRegimes.json, "
        "plus `MIF` and `XIF`, values alone, from the `flowCode` description of "
        "`docs/upstream/apidocs/comtrade.json` (operation `get`), which lists values without "
        "wording; upstream accepted both and counted no row, so both are unproven "
        "(`tests/fixtures/get/count_flow_code_mif.json`, `count_flow_code_xif.json` and the "
        "two of four reporters in 2020, HTTP 200). Exceptions and evidence are in the "
        "file's `note`"
    ),
    "freqCode": (
        "`id` and `text` of https://comtradeapi.un.org/files/v1/app/reference/Frequency.json, "
        "which `ListofReferences.json` lists for the variable Frequency, the rows whose id the "
        "`freqCode` enum of `docs/upstream/apidocs/comtrade.json` (operation `get`) lists; the "
        "file's `Q` left out, as the file's `note` says"
    ),
    "mosCode": (
        "`id` and `text` of https://comtradeapi.un.org/files/v1/app/reference/ModeOfSupply.json. "
        "The file's ids (`0`, `Mode 1` to `Mode 4`), of which `mosCode` takes `0` alone: "
        "`data/v1/get` accepts `mosCode` though the spec does not list it, refused "
        "`Mode 1` and filtered by `0` to `4` "
        "(`tests/fixtures/get/count_services_eb10_mos_code_*.json`), so `mos_code` of "
        "`count_data` and `get_data` takes `0` to `4`; the file's `note` says the same"
    ),
    "motCode": (
        "`id` and `text` of "
        "https://comtradeapi.un.org/files/v1/app/reference/ModeOfTransportCodes.json"
    ),
    "qtyUnitCode": (
        "`qtyCode`, as text, with `qtyAbbr` and `qtyDescription`, of "
        "https://comtradeapi.un.org/files/v1/app/reference/QuantityUnits.json, the codes "
        "`qtyUnitCode` and `altQtyUnitCode` carry on trade rows"
    ),
    "typeCode": (
        "`docs/upstream/apidocs/comtrade.json`, operation `get`, the `typeCode` enum, values "
        "alone: no reference file of UN Comtrade's lists them (snapshot of "
        "https://comtradeapi.un.org/files/v1/app/apim/comtrade.json)"
    ),
    "Reporters": _rows_of(
        "https://comtradeapi.un.org/files/v1/app/reference/Reporters.json, every column "
        "({rows} rows)"
    ),
    "partnerAreas": _rows_of(
        "https://comtradeapi.un.org/files/v1/app/reference/partnerAreas.json, every column "
        "({rows} rows)"
    ),
    "country_area_code_iso": _rows_of(
        "https://comtradeapi.un.org/files/v1/app/reference/country_area_code_iso.json ({rows} "
        "rows). Not in `ListofReferences.json`; it is the table the official "
        "`comtradeapicall` package (1.3.2, `convertCountryIso3ToCode`) reads to map ISO "
        "alpha-3 codes to UN Comtrade's"
    ),
    "TradeDataItems": _rows_of(
        "https://comtradeapi.un.org/files/v1/app/reference/TradeDataItems.json, every column "
        "({rows} rows); also in the snapshot as `docs/upstream/reference/TradeDataItems.json`"
    ),
    "ListofReferences": _rows_of(
        "https://comtradeapi.un.org/files/v1/app/reference/ListofReferences.json, the index of "
        "the reference files, every column ({rows} rows: `category`, `variable`, "
        "`description`, `fileuri`); also in the snapshot as "
        "`docs/upstream/reference/ListofReferences.json`"
    ),
}
"""The Origin of each list's provenance row in ``reference/README.md``, as the README keeps it."""


def _listed(name: str, fetch: Callable[[str], PackagedList]) -> Listed:
    return Listed(name, functools.partial(fetch, name), origin=ORIGINS[name])


LISTS = Lists(
    package=PACKAGE,
    lists=(
        *(_listed(name, from_file) for name in LISTS_FROM_FILES),
        *(_listed(name, from_spec) for name in SPEC_LISTS),
        *(_listed(name, table) for name in TABLES),
    ),
    packaged=(*PACKAGED_LISTS, *PACKAGED_TABLES),
    client=client,
    quota_header=None,
)
"""The fifteen packaged lists and tables, the ``clCode`` list before the ``ListofReferences``
table, which the client's cache then answers; no enum."""


def main(argv: Sequence[str] | None = None) -> int:
    """Run core's frame on ``LISTS``: every list, some with ``--only``, or ``--render-only``."""
    return run(LISTS, argv)


if __name__ == "__main__":
    raise SystemExit(main())
