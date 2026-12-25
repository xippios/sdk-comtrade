"""The maintenance scripts under ``scripts/``, checked without a request or a key.

``scripts/refresh_reference.py`` is a declaration of core's frame (sdk-core ADR-0062), whose
command line, fetch, write and count are core's and tested there; what stays here is what
the script declares and checks. The rows of a reference file reach it through a replaced
wrapper: a few shaped by hand, those of the snapshot under ``docs/upstream/reference/`` or
the packaged records, some with a value changed.
"""

import importlib.util
import json
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest
import respx
from pydantic import ConfigDict, Field
from xippios.core import (
    Answer,
    PackagedList,
    RetryPolicy,
    TransportError,
    UpstreamModel,
    ValidationError,
)

from xippios.comtrade import api, tasks
from xippios.comtrade._client import client
from xippios.comtrade.models import MotCodeValue, PartnerArea, ReferenceCode, Reporter
from xippios.comtrade.params import PACKAGE, PACKAGED_LISTS, PACKAGED_TABLES

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
REFERENCE = ROOT / "src/xippios/comtrade/reference"
SNAPSHOT = ROOT / "docs/upstream/reference"
KEY_HEADER = "Ocp-Apim-Subscription-Key"


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


reference = _load("refresh_reference")


def test_refresh_reference_declares_the_packaged_lists_and_no_quota_header() -> None:
    """One ``Listed`` per file under ``reference/``, no enum, and no quota header.

    UN Comtrade's ``x-ratelimit-*`` headers count the per-second pace, not the daily quota.
    """
    lists = reference.LISTS
    names = [listed.name for listed in lists.lists]
    assert names == [
        "clCode", "flowCode", "customsCode", "motCode", "mosCode", "qtyUnitCode", "freqCode",
        "typeCode", "breakdownMode", "aggregateBy",
        "Reporters", "partnerAreas", "country_area_code_iso", "TradeDataItems",
        "ListofReferences",
    ]  # fmt: skip
    assert reference.LISTS_FROM_FILES["freqCode"][0] == "Frequency.json"
    assert list(reference.SPEC_LISTS) == ["typeCode", "breakdownMode", "aggregateBy"]
    files = {path.stem for path in REFERENCE.glob("*.json")}
    assert set(names) == set(lists.packaged) == {*PACKAGED_LISTS, *PACKAGED_TABLES} == files
    assert names.index("clCode") < names.index("ListofReferences")
    assert lists.package == PACKAGE
    assert lists.client is client
    assert lists.quota_header is None
    assert all(listed.enum is None for listed in lists.lists)


def test_refresh_reference_writes_the_provenance_rows_as_committed() -> None:
    """Each list's row, its origin and its fetch time, is the row ``reference/README.md`` holds.

    The frame writes ``| `<name>.json` | <origin> | <fetched> |`` under the table's one
    header, so a refresh that changes no list leaves the README's rows as they stand.
    """
    rows = set((REFERENCE / "README.md").read_text(encoding="utf-8").splitlines())
    for listed in reference.LISTS.lists:
        packaged = PackagedList.load(PACKAGE, listed.name)
        origin = listed.origin if isinstance(listed.origin, str) else listed.origin(packaged)
        fetched = f"{packaged.fetched:%Y-%m-%dT%H:%M:%SZ}"
        assert f"| `{listed.name}.json` | {origin} | {fetched} |" in rows, listed.name


def test_refresh_reference_reads_the_spec_lists_as_packaged() -> None:
    """The three lists of the spec snapshot hold the records their files hold, read offline."""
    for name in reference.SPEC_LISTS:
        packaged = PackagedList.load(PACKAGE, name)
        read = reference.from_spec(name)
        assert (read.param, read.endpoint, read.records) == (
            packaged.param,
            packaged.endpoint,
            packaged.records,
        ), name


def test_refresh_reference_reads_type_code_without_words() -> None:
    """``typeCode``'s values alone: UN Comtrade lists no reference file of them.

    A label names a code in upstream's own words, from upstream's own list (sdk-core
    docs/conventions.md, §14, sentence 3), and the wording of a parameter's description is
    none, so ``C`` and ``S`` stand alone, as ``breakdownMode``'s values do.
    """
    read = reference.from_spec("typeCode")
    assert read.records == [{"typeCode": "C"}, {"typeCode": "S"}]
    assert read.endpoint == "files/v1/app/apim/comtrade.json"


HANDED_AT = datetime(2026, 11, 27, 9, 0, 0, tzinfo=UTC)
"""The ``retrieved_at`` of the replaced wrapper's answer below."""


def _hand_rows(monkeypatch: pytest.MonkeyPatch, rows: list[dict[str, Any]]) -> list[str]:
    """Replace ``api.reference_rows`` so that it hands ``rows`` on as the file's asked for.

    No route serves the rows and no ``classify`` reads them: they reach the script through
    the replaced wrapper, so nothing is sent. The rows are an input of the test, not an
    answer from UN Comtrade. The list returned names each file the script asked for.
    """
    asked: list[str] = []

    async def reference_rows(name: str) -> Answer[list[dict[str, Any]]]:
        asked.append(name)
        return Answer(rows, HANDED_AT)

    monkeypatch.setattr(api, "reference_rows", reference_rows)
    return asked


def test_refresh_reference_reads_the_words_of_freq_code_from_frequency_json(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``freqCode`` is the ``id`` of each row of ``Frequency.json`` with its ``text``.

    The rows are read by their model, ``ReferenceCode``, as the other code lists of UN
    Comtrade's reference files are, in place of the words cut from the spec's description
    ("Trade frequency: A for annual and M for monthly"), by the maintainer's decision of
    2026-11-26 (https://github.com/xippios/sdk-comtrade/issues/68).
    """
    asked = _hand_rows(monkeypatch, [{"id": "A", "text": "Annual"}, {"id": "M", "text": "Monthly"}])
    read = reference.from_file("freqCode")
    assert asked == ["Frequency.json"]
    assert read.param == "freqCode"
    assert read.endpoint == "files/v1/app/reference/Frequency.json"
    assert read.fetched == HANDED_AT
    assert read.records == [
        {"freqCode": "A", "text": "Annual"},
        {"freqCode": "M", "text": "Monthly"},
    ]
    assert read.note == f"{FREQUENCY_NOTE}."


FREQUENCY_NOTE = (
    "The ids of Frequency.json that the freqCode enum of docs/upstream/apidocs/comtrade.json "
    "(operation get) lists, with their text"
)
"""What the ``freqCode`` list is, the opening of its ``note``."""


def test_refresh_reference_leaves_out_a_frequency_that_the_spec_does_not_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A row of ``Frequency.json`` whose id the spec's ``freqCode`` enum lacks is left out.

    The list holds the codes that every task takes, ``A`` and ``M``, with the file's words,
    and its ``note`` names each row left out with its text, by the maintainer's decision of
    2026-11-27 (https://github.com/xippios/sdk-comtrade/issues/68).
    """
    _hand_rows(
        monkeypatch,
        [
            {"id": "A", "text": "Annual"},
            {"id": "Q", "text": "Quarterly"},
            {"id": "M", "text": "Monthly"},
        ],
    )
    read = reference.from_file("freqCode")
    assert read.records == [
        {"freqCode": "A", "text": "Annual"},
        {"freqCode": "M", "text": "Monthly"},
    ]
    assert read.note == (
        f"{FREQUENCY_NOTE}. Q (Quarterly) left out: a row of Frequency.json that the enum "
        "does not list."
    )


def test_the_note_of_a_list_in_both_tables_holds_the_sentences_of_both(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A list that ``WITHIN_ENUM`` cuts and ``SUPPLEMENTS`` reconciles says both in its ``note``.

    No packaged list stands in both tables, so the test declares ``freqCode`` in the second
    too, with a recorded count of annual rows as the evidence of ``A``. The sentence on the
    row left out keeps the form that ``tasks.LEFT_OUT`` reads, and the exception's follows it
    (https://github.com/xippios/sdk-comtrade/issues/82).
    """
    origin = "docs/upstream/apidocs/comtrade.json, operation get, parameter freqCode, enum"
    monkeypatch.setitem(
        reference.SUPPLEMENTS,
        "freqCode",
        (origin, lambda spec: reference._enum(spec, "freqCode"), False),
    )
    monkeypatch.setitem(reference.EVIDENCE, "freqCode", {"A": ("count_ch_exports_2023.json",)})
    _hand_rows(
        monkeypatch,
        [
            {"id": "A", "text": "Annual"},
            {"id": "Q", "text": "Quarterly"},
            {"id": "M", "text": "Monthly"},
        ],
    )
    read = reference.from_file("freqCode")
    assert read.records == [
        {"freqCode": "A", "text": "Annual"},
        {"freqCode": "M", "text": "Monthly"},
    ]
    left_out = "Q (Quarterly) left out: a row of Frequency.json that the enum does not list."
    kept = (
        "A kept: in the reference file; upstream answered it with rows "
        "(tests/fixtures/get/count_ch_exports_2023.json, HTTP 200, count 32)."
    )
    assert read.note == f"{FREQUENCY_NOTE}, reconciled with {origin}. {left_out} {kept}"
    assert tasks.LEFT_OUT.findall(read.note) == [left_out]


def _live_declaration() -> ModuleType:
    """``tests/test_live.py``, loaded by its path: it declares the nightly comparison's lists."""
    spec = importlib.util.spec_from_file_location("live_declaration", ROOT / "tests/test_live.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_nightly_run_compares_freq_code_as_a_refresh_writes_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``freqCode`` stands in ``LIVE_LISTS``, fetched by the declaration of this script.

    So the comparison holds the rows that a refresh writes, ``Frequency.json`` cut to the
    spec's enum, ``Q`` left out, at one request more a night, without the key
    (https://github.com/xippios/sdk-comtrade/issues/79).
    """
    live = _live_declaration()
    assert "freqCode" not in live.NO_LIVE_LIST
    codes, fetch = live.LIVE_LISTS["freqCode"]
    assert (codes.list_name, codes.code) == ("freqCode", "freqCode")
    asked = _hand_rows(
        monkeypatch,
        [
            {"id": "A", "text": "Annual"},
            {"id": "Q", "text": "Quarterly"},
            {"id": "M", "text": "Monthly"},
        ],
    )
    assert fetch() == [{"freqCode": "A", "text": "Annual"}, {"freqCode": "M", "text": "Monthly"}]
    assert asked == ["Frequency.json"]


def _packaged_files() -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in sorted(REFERENCE.iterdir())}


@pytest.fixture
def packaged_files() -> Iterator[dict[str, bytes]]:
    """The files under ``reference/`` by name, put back after a run that wrote one."""
    before = _packaged_files()
    yield before
    for name, content in before.items():
        if (REFERENCE / name).read_bytes() != content:
            (REFERENCE / name).write_bytes(content)


@pytest.mark.parametrize(
    ("rows", "error", "message"),
    [
        ([{"id": "M", "text": "Monthly"}], SystemExit, "no row of A,"),
        ([{"id": "A", "text": "Annual"}], SystemExit, "no row of M,"),
        (
            [{"id": "A", "text": "Annual", "order": 1}, {"id": "M", "text": "Monthly", "order": 2}],
            SystemExit,
            r"keys \['order'\] are not in ReferenceCode",
        ),
        (
            [{"freqCode": "A", "freqDesc": "Annual"}, {"freqCode": "M", "freqDesc": "Monthly"}],
            ValidationError,
            r"reference/Frequency\.json: .+ first at id \(missing\)",
        ),
    ],
    ids=["without-A", "without-M", "a-key-the-model-lacks", "rows-of-another-model"],
)
def test_refresh_reference_stops_before_it_writes_where_frequency_json_differs(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    packaged_files: dict[str, bytes],
    rows: list[dict[str, Any]],
    error: type[BaseException],
    message: str,
) -> None:
    """A run stops before it writes where the rows of ``Frequency.json`` lack ``A`` or ``M``.

    ``A`` and ``M`` are the values of the spec's ``freqCode`` enum, which every task takes;
    rows that the model does not read stop it too. The frame fetches every list before it
    writes one, so every packaged file and the provenance table keep their bytes, and the
    reading follows the fetched rows before the script runs again.
    """
    _hand_rows(monkeypatch, rows)
    with pytest.raises(error, match=message):
        reference.main(["--only", "freqCode"])
    assert _packaged_files() == packaged_files
    assert "requests sent: 0" in capsys.readouterr().out, "the replaced wrapper sent none"


def _served(name: str) -> list[dict[str, Any]]:
    """Rows of the table ``name`` as UN Comtrade serves them, as far as the repository holds them.

    ``TradeDataItems.json`` and ``ListofReferences.json`` are read from the snapshot under
    ``docs/upstream/reference/``, byte for byte as served. The snapshot holds no other table,
    so the rows of the three area tables are the packaged records, which a build wrote.
    """
    snapshot = SNAPSHOT / f"{name}.json"
    if snapshot.exists():
        return list(json.loads(snapshot.read_text(encoding="utf-8"))["results"])
    return [dict(record) for record in PackagedList.load(PACKAGE, name).records]


@pytest.mark.parametrize("name", [*PACKAGED_TABLES])
def test_a_table_is_written_with_the_values_served(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """Every value of every row is written as served, the padded texts and the dates among them.

    One table's values change their form by design: ``TradeDataItems.json`` serves its four
    flags as text, ``"True"`` and ``"False"``, and the packaged table holds the booleans that
    ``TradeDataItem`` reads.
    """
    rows = _served(name)
    _hand_rows(monkeypatch, rows)
    flags = {"True": True, "False": False}
    written = reference.table(name).records
    assert written == [{key: flags.get(value, value) for key, value in row.items()} for row in rows]


class _StrippedReporter(Reporter):
    model_config = ConfigDict(str_strip_whitespace=True)


class _StrippedPartnerArea(PartnerArea):
    model_config = ConfigDict(str_strip_whitespace=True)


class _StrippedReferenceCode(ReferenceCode):
    model_config = ConfigDict(str_strip_whitespace=True)


@pytest.mark.parametrize(
    ("name", "model", "key"),
    [
        ("Reporters", _StrippedReporter, "reporterDesc"),
        ("partnerAreas", _StrippedPartnerArea, "PartnerDesc"),
    ],
)
def test_refresh_reference_stops_before_it_writes_where_a_row_model_changes_a_value(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    packaged_files: dict[str, bytes],
    name: str,
    model: type[UpstreamModel],
    key: str,
) -> None:
    """A run stops before it writes a table whose row model gives a value back changed.

    The model strips its texts. The rows are the packaged records without the spaces that UN
    Comtrade pads some texts with, but for one space after a text of the last row. A test that
    holds a packaged record against its model passes on the file such a run would write, both
    changed alike (https://github.com/xippios/sdk-comtrade/issues/41).
    """
    rows = [
        {field: value.strip() if isinstance(value, str) else value for field, value in row.items()}
        for row in _served(name)
    ]
    rows[-1][key] += " "
    monkeypatch.setitem(reference.PACKAGED_TABLES, name, model)
    _hand_rows(monkeypatch, rows)
    with pytest.raises(SystemExit) as stopped:
        reference.main(["--only", name])
    assert str(stopped.value) == (
        f"{name}.json: {model.__name__} changes the value of ['{key}'] in row {len(rows)} of "
        f"{len(rows)}"
    )
    assert _packaged_files() == packaged_files
    assert "requests sent: 0" in capsys.readouterr().out, "the replaced wrapper sent none"


@pytest.mark.parametrize(
    ("name", "changed"),
    [
        ("Reporters", {"entryEffectiveDate": "1900-01-01T00:00:00.1234567"}),
        ("partnerAreas", {"PartnerCode": "4"}),
        ("partnerAreas", {"isGroup": 0}),
        ("TradeDataItems", {"isInBulkFileFinal": "true"}),
    ],
    ids=["a-date-it-cuts", "a-code-as-text", "a-flag-as-a-number", "a-flag-spelt-otherwise"],
)
def test_a_table_stops_where_a_value_is_served_in_a_form_that_the_model_does_not_keep(
    monkeypatch: pytest.MonkeyPatch, name: str, changed: dict[str, Any]
) -> None:
    """A value that the model reads and gives back otherwise stops the build.

    The models stand as they are, and one value of the first row is replaced. The message
    names the file, the row and the key and never the value, since the nightly run fetches
    through the same build and its log is public (conventions §10).
    """
    [first, *others] = _served(name)
    _hand_rows(monkeypatch, [{**first, **changed}, *others])
    with pytest.raises(SystemExit) as stopped:
        reference.table(name)
    assert str(stopped.value) == (
        f"{name}.json: {PACKAGED_TABLES[name].__name__} changes the value of {[*changed]} in "
        f"row 1 of {len(others) + 1}"
    )


def test_a_code_list_stops_where_its_row_model_changes_a_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The rows that the code lists are read from are compared as a table's are.

    ``QuantityUnits.json`` is handed on with its code as text, which ``QuantityUnit`` reads as
    a number, and ``Frequency.json`` to a model that strips its texts.
    """
    _hand_rows(monkeypatch, [{"qtyCode": "8", "qtyAbbr": "kg", "qtyDescription": "Kilograms"}])
    with pytest.raises(SystemExit, match=r"QuantityUnits\.json: .+ \['qtyCode'\] in row 1 of 1"):
        reference.from_file("qtyUnitCode")
    monkeypatch.setattr(reference, "ReferenceCode", _StrippedReferenceCode)
    _hand_rows(monkeypatch, [{"id": "A", "text": "Annual"}, {"id": "M", "text": "Monthly "}])
    with pytest.raises(SystemExit, match=r"Frequency\.json: .+ \['text'\] in row 2 of 2"):
        reference.from_file("freqCode")


class _StrippedMotCodeValue(MotCodeValue):
    model_config = ConfigDict(str_strip_whitespace=True)


class _WordlessMotCodeValue(UpstreamModel):
    mot_code: str = Field(validation_alias="motCode")


@pytest.mark.parametrize(
    ("model", "position"),
    [(_StrippedMotCodeValue, 2), (_WordlessMotCodeValue, 1)],
    ids=["a-text-it-strips", "a-key-it-lacks"],
)
def test_a_code_list_stops_where_its_own_model_does_not_keep_a_record(
    monkeypatch: pytest.MonkeyPatch, model: type[UpstreamModel], position: int
) -> None:
    """A record that the list's model does not give back as it is stops the build.

    The rows pass their row model, ``ReferenceCode``, and the list's own model strips the
    padded text of the second record, or has no field for the text of the first. The message
    names the list, the record's position, the model and the keys and never the record, since
    the nightly run fetches ``motCode`` through the same build and its log is public
    (conventions §10).
    """
    monkeypatch.setitem(reference.PACKAGED_LISTS, "motCode", model)
    _hand_rows(monkeypatch, [{"id": "0", "text": "All"}, {"id": "1000", "text": "Air "}])
    with pytest.raises(SystemExit) as stopped:
        reference.from_file("motCode")
    assert str(stopped.value) == (
        f"motCode: record {position} of 2 does not fit {model.__name__} at ['text']"
    )


def test_refresh_reference_sends_no_key(
    respx_mock: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every request of the declaration goes to one of eleven public reference files, keyless.

    The route refuses each connection, so no answer is built: the test reads what was sent.
    The client keeps one attempt per request, as the frame sets it for a run. The eleven are
    the ten files the packaged lists and tables are read from and ``Frequency.json``.
    """
    monkeypatch.setattr(client, "config", replace(client.config, retry=RetryPolicy(max_attempts=1)))
    sent: list[tuple[str, bool]] = []

    def refuse(request: httpx.Request) -> None:
        sent.append((str(request.url), KEY_HEADER in request.headers))
        raise httpx.ConnectError("refused by the test", request=request)

    respx_mock.get(url__startswith="https://comtradeapi.un.org/").mock(side_effect=refuse)
    for listed in reference.LISTS.lists:
        if listed.name in reference.SPEC_LISTS:
            continue
        with pytest.raises(TransportError):
            listed.fetch()
    files = {file for file, _, _ in reference.LISTS_FROM_FILES.values()}
    files |= set(reference.TABLES.values())
    assert len(files) == 11
    assert "Frequency.json" in files
    assert {url for url, _ in sent} == {
        f"https://comtradeapi.un.org/files/v1/app/reference/{file}" for file in files
    }
    assert not any(keyed for _, keyed in sent)


def test_refresh_reference_notes_say_what_the_recordings_settled() -> None:
    """The notes that the release's refresh writes, built offline from the recordings: each HS
    edition answered HTTP 500 and is refused by ``count_data`` and ``get_data``, a value
    that counted no row is unproven, one that counted rows is answered, and ``mos_code``
    takes ``0`` to ``4`` (https://github.com/xippios/sdk-comtrade/issues/26, #28 and #29)."""
    spec = reference._spec()
    packaged = [str(r["clCode"]) for r in PackagedList.load(PACKAGE, "clCode").records]
    base = [value for value in packaged if value not in ("BE", "TM")]
    values, exceptions = reference._reconcile("clCode", base, spec)
    said = " ".join(exceptions)
    for edition in ("H0", "H1", "H2", "H3", "H4", "H5", "H6"):
        assert (
            f"{edition} kept: in the reference file; upstream answered it with HTTP 500, so "
            "count_data and get_data refuse it before the call ("
        ) in said, edition
    for answered in ("S1", "S2", "S3", "EB", "HS", "B4", "B5"):
        assert f"{answered} kept: in the reference file; upstream answered it with rows (" in said
    assert (
        "EB10S kept: in the reference file; upstream accepted it and counted no row, so it is "
        "unproven ("
    ) in said
    assert "BE added: listed in" in said
    assert (
        "; upstream accepted it and counted no row, so it is unproven (tests/fixtures/get/"
        "count_cl_code_be.json, HTTP 200, count 0; " in said
    )
    assert "BE5 left out: listed in" in said
    assert {"BE", "TM"} <= set(values)
    assert "BE5" not in values
    flows = [str(r["flowCode"]) for r in PackagedList.load(PACKAGE, "flowCode").records]
    _, flow_notes = reference._reconcile(
        "flowCode", [flow for flow in flows if flow not in ("MIF", "XIF")], spec
    )
    for flow in ("MIF", "XIF"):
        assert any(
            sentence.startswith(f"{flow} added:")
            and "upstream accepted it and counted no row, so it is unproven (" in sentence
            for sentence in flow_notes
        ), flow
    mos = reference.LISTS_FROM_FILES["mosCode"][1]
    assert "not a parameter" not in mos
    assert "mos_code of count_data and get_data takes '0' to '4'" in mos
    origins = " ".join(origin for origin in reference.ORIGINS.values() if isinstance(origin, str))
    assert "unsettled" not in origins
    assert "not a task parameter" not in origins
    assert "refused before the call by `count_data` and `get_data`" in reference.ORIGINS["clCode"]
    assert (
        "`mos_code` of `count_data` and `get_data` takes `0` to `4`" in reference.ORIGINS["mosCode"]
    )
