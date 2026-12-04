"""``scripts/record_values.py`` offline: its limit, its requests, what it keeps and its stops.

The script records what UN Comtrade answers to the values the package accepts, each request
once (https://github.com/xippios/sdk-comtrade/issues/26, #28, #29, #30, #31, #75, #76, and
the tariff-line probes of #24). These tests send nothing upstream: the run is answered from
memory by recordings of this package, served at the requests each test chooses.
"""

import importlib.util
import json
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest
import respx
from xippios.core.testing import FixtureResponse, fixture_path, load_fixture

from xippios.comtrade._client import API_KEY_ENV, BASE_URL
from xippios.comtrade.api.get import UPSTREAM_NAMES as GET_NAMES
from xippios.comtrade.api.get_bilateral_data import UPSTREAM_NAMES as BILATERAL_NAMES
from xippios.comtrade.api.get_da import UPSTREAM_NAMES as GET_DA_NAMES
from xippios.comtrade.api.get_trade_balance import UPSTREAM_NAMES as TRADE_BALANCE_NAMES
from xippios.comtrade.api.get_world_share import UPSTREAM_NAMES as WORLD_SHARE_NAMES

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "record_values.py"
FIXTURES = ROOT / "tests" / "fixtures"
KEY_HEADER = "Ocp-Apim-Subscription-Key"


def load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("record_values", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["record_values"] = module
    spec.loader.exec_module(module)
    return module


values = load_script()


# What a run sends, read from the code.


def test_a_run_sends_at_most_39_requests_35_of_them_keyed() -> None:
    """Three tariff-line probes, 32 keyed recordings and 4 keyless ones, each sent once by
    core's ``send_once``: 39 attempts at most, 35 of them with the key."""
    requests = values.REQUESTS
    assert values.LIMIT == len(requests) == 39
    assert values.KEYED == sum(request.keyed for request in requests) == 35
    assert values.KEYLESS == sum(not request.keyed for request in requests) == 4
    by_issue: dict[tuple[int, bool], int] = {}
    for request in requests:
        key = (request.issue, request.keyed)
        by_issue[key] = by_issue.get(key, 0) + 1
    assert by_issue == {
        (24, True): 3,
        (31, True): 2,
        (76, True): 1,
        (28, True): 1,
        (26, True): 3,
        (29, True): 21,
        (30, True): 4,
        (31, False): 2,
        (28, False): 1,
        (75, False): 1,
    }


def test_the_probes_go_first_then_the_keyed_recordings_then_the_keyless_ones() -> None:
    """The order of the plan: the tariff-line probes, the keyed recordings of #31, #76, #28,
    #26, #29 and #30, then the keyless ones of #31, #28 and #75."""
    order: list[tuple[int, bool]] = []
    for request in values.REQUESTS:
        if not order or order[-1] != (request.issue, request.keyed):
            order.append((request.issue, request.keyed))
    assert order == [
        (24, True),
        (31, True),
        (76, True),
        (28, True),
        (26, True),
        (29, True),
        (30, True),
        (31, False),
        (28, False),
        (75, False),
    ]


def test_each_answer_is_kept_once_and_overwrites_no_recording() -> None:
    """Each request has a fixture of its own, which no committed recording holds, so that a
    fixture the run keeps is copied to ``tests/fixtures/`` without replacing one."""
    targets = [(request.wrapper, request.case) for request in values.REQUESTS]
    assert len(set(targets)) == len(targets)
    for wrapper, case in targets:
        assert not fixture_path(FIXTURES, wrapper, case).exists(), f"{wrapper}/{case}"
    assert len({(request.path, tuple(request.params.items())) for request in values.REQUESTS}) == 39


def test_each_query_is_spelled_as_its_wrapper_spells_it() -> None:
    """A request of a wrapped operation takes its wrapper's ``UPSTREAM_NAMES`` and the
    ``countOnly`` of ``get_count_only``; the tariff-line probes take the spec's names."""
    names = {
        "get": {*GET_NAMES.values(), "countOnly"},
        "get_trade_balance": set(TRADE_BALANCE_NAMES.values()),
        "get_bilateral_data": set(BILATERAL_NAMES.values()),
        "get_da": set(GET_DA_NAMES.values()),
        "get_world_share": set(WORLD_SHARE_NAMES.values()),
        "get_tariffline": {"reporterCode", "period", "partnerCode", "cmdCode", "flowCode"}
        | {"countOnly"},
        "get_da_tariffline": {"reporterCode", "period"},
    }
    prefixes = {
        "get": "/data/v1/get/",
        "get_trade_balance": "/tools/v1/getTradeBalance/",
        "get_bilateral_data": "/tools/v1/getBilateralData/",
        "get_da": "/data/v1/getDa/",
        "get_world_share": "/public/v1/getWorldShare/",
        "get_tariffline": "/data/v1/getTariffline/",
        "get_da_tariffline": "/data/v1/getDaTariffline/",
    }
    for request in values.REQUESTS:
        assert set(request.params) <= names[request.wrapper], request.case
        assert request.path.startswith(prefixes[request.wrapper]), request.case
        assert request.keyed == (request.wrapper != "get_world_share"), request.case
    assert "mosCode" in GET_NAMES.values()


def test_only_the_probes_of_a_server_error_go_on_after_one() -> None:
    """``H6`` and ``recent`` answered HTTP 500 on every earlier try, and their requests probe
    that answer again (https://github.com/xippios/sdk-comtrade/issues/28)."""
    probing = {request.case for request in values.REQUESTS if request.server_error}
    assert probing == {"count_cl_code_h6_tried_again", "ch_recent_tried_again"}


# The run, answered from memory.


def recorded(wrapper: str, case: str) -> FixtureResponse:
    """One recorded answer of this package."""
    return load_fixture(fixture_path(FIXTURES, wrapper, case)).response


COUNTED = recorded("get", "count_ch_exports_2023")
"""Switzerland's 2023 exports counted: HTTP 200, ``count`` 32."""
ANSWERS = {
    "get": recorded("get", "ch_exports_2023_breakdown_mode_classic"),
    "get_trade_balance": recorded(
        "get_trade_balance", "ch_world_2023_include_desc_breakdown_mode_classic"
    ),
    "get_bilateral_data": recorded("get_bilateral_data", "ch_us_exports_2023"),
    "get_da": recorded("get_da", "ch_2023"),
    "get_world_share": recorded("get_world_share", "ch_2023"),
    "get_tariffline": recorded("get", "ch_exports_2023_breakdown_mode_classic"),
    "get_da_tariffline": recorded("get_da", "ch_2023"),
}
"""The answer each operation is served with: one row of its own recordings, the tariff-line
operations, never recorded, the rows of ``data/v1/get`` and ``getDa``."""
SERVER_ERRORS = {
    "count_cl_code_h6_tried_again": recorded("get", "count_cl_code_h6"),
    "ch_recent_tried_again": recorded("get_world_share", "ch_recent"),
}
"""The HTTP 500 that ``H6`` and ``recent`` were answered with, served at their new tries."""

Answer = FixtureResponse | httpx.Response | Exception


class Upstream:
    """UN Comtrade answered from memory, every request it received in order.

    NOT RECORDED at these queries: each request is answered with a recording of its
    operation, ``count_ch_exports_2023`` for a count, the HTTP 500 of ``H6`` and ``recent``
    at their new tries, and the tariff-line operations with the rows of ``data/v1/get`` and
    ``getDa``; a test asserts only what was sent and what the run keeps of it, never what
    UN Comtrade answers to these queries (conventions §10, kind 3).
    """

    def __init__(self, router: respx.MockRouter) -> None:
        self.sent: list[httpx.Request] = []
        self.answers: dict[str, Answer] = {}
        router.get(url__startswith=BASE_URL).mock(side_effect=self.answer)

    def answer(self, request: httpx.Request) -> httpx.Response:
        """The answer to ``request``, by the case it is (conventions §10, kind 3)."""
        self.sent.append(request)
        case = case_of(request)
        chosen = self.answers.get(case.case) or SERVER_ERRORS.get(case.case)
        if chosen is None:
            chosen = COUNTED if "countOnly" in case.params else ANSWERS[case.wrapper]
        if isinstance(chosen, Exception):
            raise chosen
        if isinstance(chosen, httpx.Response):
            return chosen
        return httpx.Response(chosen.status, headers=chosen.headers, content=chosen.content)


def case_of(request: httpx.Request) -> Any:
    """The request of ``REQUESTS`` that ``request`` sends, by its path and query."""
    sent = (request.url.path, sorted(request.url.params.multi_items()))
    [found] = [
        candidate
        for candidate in values.REQUESTS
        if (candidate.path, sorted(candidate.params.items())) == sent
    ]
    return found


@pytest.fixture
def upstream(respx_mock: respx.MockRouter) -> Upstream:
    """UN Comtrade answered from memory by this package's recordings (conventions §10, kind 3)."""
    return Upstream(respx_mock)


def manifest(folder: Path) -> list[list[str]]:
    return [line.split("\t") for line in (folder / "manifest.tsv").read_text("utf-8").splitlines()]


def kept(folder: Path, number: int) -> Path:
    request = values.REQUESTS[number - 1]
    return fixture_path(folder, request.wrapper, request.case)


def test_a_run_sends_each_request_once_and_keeps_each_answer(
    upstream: Upstream, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The whole run: 39 requests in their order, each once, the key with the 35 keyed ones
    and none with the 4 of the public operation, and each answer kept as its fixture with its
    line in the manifest. The HTTP 500 of ``H6`` and of ``recent`` are kept, and the run goes
    on after them."""
    assert values.main(["--keep", str(tmp_path)]) == 0
    assert len(upstream.sent) == values.LIMIT
    assert [case_of(request) for request in upstream.sent] == list(values.REQUESTS)
    for request, sent in zip(values.REQUESTS, upstream.sent, strict=True):
        assert (KEY_HEADER in sent.headers) == request.keyed, request.case
        fixture = load_fixture(fixture_path(tmp_path, request.wrapper, request.case))
        assert fixture.request.url == str(sent.url)
        assert KEY_HEADER.lower() not in json.dumps(fixture.model_dump(mode="json")).lower()
    rows = manifest(tmp_path)
    assert [row[0] for row in rows] == [str(number) for number in range(1, 40)]
    assert rows[0][1:5] == [
        "#24",
        "get_tariffline/ch_coffee_imports_from_brazil_2023.json",
        "key",
        "200",
    ]
    assert rows[6][1:5] == ["#28", "get/count_cl_code_h6_tried_again.json", "key", "500"]
    assert rows[6][7:9] == ["-", "-"]
    assert rows[37][1:5] == [
        "#28",
        "get_world_share/ch_recent_tried_again.json",
        "no key",
        "500",
    ]
    assert rows[37][7:9] == ["-1", "0"]
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == (
        "sending at most 39 requests to https://comtradeapi.un.org through xippios-comtrade's "
        "client, each once: 35 with the key, 4 without; 39 attempts at most"
    )
    assert lines[2] == (
        "2/39 #24 get_tariffline/count_ch_coffee_imports_from_brazil_2023: HTTP 200, count 32, "
        f"{len(COUNTED.content):,} bytes"
    )
    assert lines[7] == (
        "7/39 #28 get/count_cl_code_h6_tried_again: HTTP 500, "
        f"{len(SERVER_ERRORS['count_cl_code_h6_tried_again'].content):,} bytes: "
        "Something went wrong. Please try again."
    )
    assert lines[-1] == "sent 39 requests, 35 with the key"


def test_an_empty_answer_and_a_refusal_are_kept_and_the_run_goes_on(
    upstream: Upstream, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An answer without rows, a refusal of a value and the spec's 403 "User not allowed" are
    answers the run records: each is kept, and every request after it is sent.

    NOT RECORDED: the 403 "User not allowed" that the Tools spec documents for a free key that
    is not on its allow-list, composed in the shape of the recorded 401, ``statusCode`` and
    ``message`` (conventions §10, kind 2). The count of 0 and the HTTP 400 are recordings of
    ``data/v1/get``, served at other queries of it (kind 3).
    """
    upstream.answers = {
        "ch_coffee_imports_from_brazil_2023": httpx.Response(
            403, json={"statusCode": 403, "message": "User not allowed"}
        ),
        "count_ch_exports_2023_cmd_code_all": recorded("get", "count_cl_code_be5"),
        "count_cl_code_h0_1995": recorded("get", "count_zero_ch_1900"),
        "ch_world_2023": recorded("get_trade_balance", "ch_world_1900_empty"),
    }
    assert values.main(["--keep", str(tmp_path)]) == 0
    assert len(upstream.sent) == values.LIMIT
    rows = {row[2]: row for row in manifest(tmp_path)}
    refused = rows["get/count_ch_exports_2023_cmd_code_all.json"]
    assert (refused[4], refused[7], refused[8]) == ("400", "-", "-")
    assert (
        rows["get/count_cl_code_h0_1995.json"][4],
        rows["get/count_cl_code_h0_1995.json"][7],
    ) == (
        "200",
        "0",
    )
    empty = rows["get_trade_balance/ch_world_2023.json"]
    assert (empty[4], empty[7], empty[8]) == ("200", "0", "0")
    assert rows["get_tariffline/ch_coffee_imports_from_brazil_2023.json"][4] == "403"
    fixture = load_fixture(kept(tmp_path, 6))
    assert fixture.response.status == 400
    assert json.loads(fixture.response.body or "")["error"] == "Invalid parameter value"
    out = capsys.readouterr().out
    assert "1/39 #24 get_tariffline/ch_coffee_imports_from_brazil_2023: HTTP 403, " in out
    assert ": User not allowed\n" in out
    assert (
        "6/39 #76 get/count_ch_exports_2023_cmd_code_all: HTTP 400, "
        f"{len(recorded('get', 'count_cl_code_be5').content):,} bytes: Invalid parameter value "
        "(The field clCode is invalid)\n"
    ) in out


def quota_spent() -> httpx.Response:
    """NOT RECORDED: the 403 that the spec documents for a spent quota, composed in the shape of
    the recorded 401 and 429, ``statusCode`` and ``message`` (conventions §10, kind 2)."""
    return httpx.Response(
        403,
        json={
            "statusCode": 403,
            "message": "Out of call volume quota. Quota will be replenished in 05:12:34.",
        },
    )


def server_error() -> httpx.Response:
    """NOT RECORDED: the recorded count of Switzerland's 2023 exports served at HTTP 503, a
    form upstream was not seen to send for it (conventions §10, kind 4)."""
    return httpx.Response(503, headers=COUNTED.headers, content=COUNTED.content)


STOPS: dict[str, tuple[Callable[[], Answer], str]] = {
    "429": (
        lambda: recorded("get", "count_rate_limited"),
        "HTTP 429, upstream's refusal of the pace",
    ),
    "401": (lambda: recorded("get", "invalid_key"), "HTTP 401, the key refused"),
    "403 quota": (quota_spent, "HTTP 403 naming the quota"),
    "503": (server_error, "HTTP 503, a server error that no request of the run probes"),
}
"""Each answer that ends a run, and the reason its last line gives. The 429 and the 401 are
recordings of ``data/v1/get`` served at another query of it (conventions §10, kind 3)."""


@pytest.mark.parametrize("stop", list(STOPS))
def test_the_run_stops_after_an_answer_that_ends_it(
    stop: str, upstream: Upstream, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The answer that ends the run is kept with its line, and no request follows it: the
    run returns 1, its last line naming the requests sent and the reason."""
    answer, reason = STOPS[stop]
    number = 12  # the second of #29's counts, H1 over every reporter in 2000
    upstream.answers = {values.REQUESTS[number - 1].case: answer()}
    assert values.main(["--keep", str(tmp_path)]) == 1
    assert len(upstream.sent) == number
    assert len(manifest(tmp_path)) == number
    assert manifest(tmp_path)[-1][2] == "get/count_cl_code_h1_2000.json"
    assert kept(tmp_path, number).exists()
    assert not kept(tmp_path, number + 1).exists()
    last = capsys.readouterr().out.splitlines()[-1]
    assert last == f"stopped after {number} requests, {number} with the key: Stop: {reason}"


def test_the_run_stops_at_a_failure_in_transit(
    upstream: Upstream, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A request that fails in transit keeps nothing and ends the run; it is not sent again.

    The failure is an input of the test, not an answer from UN Comtrade.
    """
    number = 36
    upstream.answers = {values.REQUESTS[number - 1].case: httpx.ConnectError("refused")}
    assert values.main(["--keep", str(tmp_path)]) == 1
    assert len(upstream.sent) == number
    assert len(manifest(tmp_path)) == number - 1
    assert not kept(tmp_path, number).exists()
    last = capsys.readouterr().out.splitlines()[-1]
    assert last.startswith(f"stopped after {number} requests, 35 with the key: TransportError: ")


def test_the_run_stops_at_its_limit_before_sending(upstream: Upstream, tmp_path: Path) -> None:
    """A run that has sent ``LIMIT`` requests sends no further one."""
    run = values.Run(tmp_path)
    run.sent = values.LIMIT
    with pytest.raises(values.Stop, match=r"^the limit of 39 requests, 39 sent$"):
        run.send(values.REQUESTS[0])
    assert upstream.sent == []


def test_a_folder_that_holds_a_run_is_refused(upstream: Upstream, tmp_path: Path) -> None:
    """The run is not sent again into the folder of an earlier one."""
    (tmp_path / "manifest.tsv").write_text("", encoding="utf-8")
    with pytest.raises(SystemExit, match="holds a run already; nothing was sent"):
        values.main(["--keep", str(tmp_path)])
    assert upstream.sent == []


def test_without_the_key_nothing_is_sent(
    upstream: Upstream, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The run checks the key's variable by name before it starts."""
    monkeypatch.delenv(API_KEY_ENV)
    with pytest.raises(SystemExit, match=f"^{API_KEY_ENV} is not set; nothing was sent$"):
        values.main(["--keep", str(tmp_path / "run")])
    assert upstream.sent == []
    assert not (tmp_path / "run").exists()
