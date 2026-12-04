"""Record what UN Comtrade answers to the values the package accepts, each request once.

The package accepts values that no recording shows upstream answering with rows, and offers
variants that no recording covers. One run asks each once and keeps its answer as a fixture,
``REQUESTS`` in this order:

- three probes of the tariff-line operations that no task wraps yet,
  ``data/v1/getTariffline``, the same with ``countOnly`` and ``data/v1/getDaTariffline``:
  whether the free key reaches them, or the spec's HTTP 403 "User not allowed"
  (https://github.com/xippios/sdk-comtrade/issues/24);
- then 32 recordings with the key: a month with ``freqCode`` ``A`` and a year with ``M`` on
  ``data/v1/get`` (https://github.com/xippios/sdk-comtrade/issues/31), ``cmdCode=ALL``
  (https://github.com/xippios/sdk-comtrade/issues/76), ``clCode=H6`` once more
  (https://github.com/xippios/sdk-comtrade/issues/28), ``mosCode`` ``2``, ``3`` and ``4``
  (https://github.com/xippios/sdk-comtrade/issues/26), the twelve classifications and two
  flows counted 0 so far, each on a year it was in use and over every reporter, and ``BE4``,
  ``BE5`` and ``EBSDMX`` on both Tools and ``BE5`` on ``getDa``
  (https://github.com/xippios/sdk-comtrade/issues/29), and ``flowCode=M`` on
  ``getBilateralData`` and ``getTradeBalance`` with ``aggregateBy``, with
  ``breakdownMode=plus`` and without ``includeDesc``
  (https://github.com/xippios/sdk-comtrade/issues/30);
- then 4 without the key on ``public/v1/getWorldShare``: the month with ``A`` and the year
  with ``M``, ``period=recent`` once more, and neither ``reporterCode`` nor ``period``
  (https://github.com/xippios/sdk-comtrade/issues/75).

That is ``LIMIT``, 39 requests: ``KEYED``, 35, with the key in ``COMTRADE_API_KEY``, which
the run checks by name before it starts and never reads, and ``KEYLESS``, 4, without it.
Each is sent by core's ``send_once`` through this package's client, its pace of one request
every 1.5 s and its quota policy: once, never retried, never answered from the cache and
never stored in it (sdk-core ADR-0066, decision 3). So a run makes at most 39 attempts, 35
of them keyed. Each query is built as the package's wrappers build it, by their
``UPSTREAM_NAMES``; the two tariff-line operations, which no wrapper serves yet, take the
spec's names in the spec's order.

``--keep DIR`` runs it once: each answer is written to DIR as it arrives, as the fixture
``<wrapper>/<case>.json`` that core's ``write_fixture`` lays out, so that a fixture the
package keeps is copied to ``tests/fixtures/`` as it stands, with its line in
``manifest.tsv``: its number, the issue it answers, the fixture, whether the key was sent,
the status, the content type, the bytes, upstream's ``count``, the rows of ``data`` and the
time it was recorded. The run stops after the answer that ends it, which it keeps: HTTP 429,
HTTP 401, an HTTP 403 that names the quota, or a 5xx other than the HTTP 500 that ``H6`` and
``recent`` were answered with before and that their requests probe again. It stops at a
failure in transit, at an answer it cannot keep and at ``LIMIT``, and is not sent again: a
folder that holds a manifest is refused. An empty answer and a refusal are answers, kept, and
the run goes on. Run from the repository root, with the key in the environment::

    uv run python scripts/record_values.py --keep .local/record-values
"""

import argparse
import dataclasses
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import httpx
from xippios.core import XippiosError
from xippios.core.testing import fixture_from_response, fixture_path, send_once, write_fixture

from xippios.comtrade._client import API_KEY_ENV, BASE_URL, client
from xippios.comtrade.api._query import upstream_query
from xippios.comtrade.api.get import ENDPOINT as GET
from xippios.comtrade.api.get import UPSTREAM_NAMES as GET_NAMES
from xippios.comtrade.api.get_bilateral_data import ENDPOINT as BILATERAL
from xippios.comtrade.api.get_bilateral_data import UPSTREAM_NAMES as BILATERAL_NAMES
from xippios.comtrade.api.get_da import ENDPOINT as GET_DA
from xippios.comtrade.api.get_da import UPSTREAM_NAMES as GET_DA_NAMES
from xippios.comtrade.api.get_trade_balance import ENDPOINT as TRADE_BALANCE
from xippios.comtrade.api.get_trade_balance import UPSTREAM_NAMES as TRADE_BALANCE_NAMES
from xippios.comtrade.api.get_world_share import ENDPOINT as WORLD_SHARE
from xippios.comtrade.api.get_world_share import UPSTREAM_NAMES as WORLD_SHARE_NAMES


@dataclasses.dataclass(frozen=True)
class Request:
    """One request of a run and the fixture its answer is kept as.

    Attributes:
        issue: The public issue of sdk-comtrade whose question the answer settles, e.g. 29.
        wrapper: The fixture's directory, its operation's wrapper (conventions §10), e.g.
            ``"get"``.
        case: The fixture's name, e.g. ``"count_cl_code_h0_1995"``.
        path: The request's path, e.g. ``"/data/v1/get/C/A/H0"``.
        params: Its query, in upstream's spelling and order.
        keyed: Whether the key is sent; the public operations go without it.
        settles: What its answer settles.
        server_error: Whether a 5xx is the answer it probes, HTTP 500 having answered the
            value on every earlier try: such an answer is kept and the run goes on.
    """

    issue: int
    wrapper: str
    case: str
    path: str
    params: dict[str, str]
    keyed: bool
    settles: str
    server_error: bool = False


CH_EXPORTS: dict[str, Any] = {
    "reporter_code": "757",
    "period": "2023",
    "partner_code": "0",
    "cmd_code": "TOTAL",
    "flow_code": "X",
}
"""Switzerland's 2023 exports to the World, all goods: the query of the recorded counts."""

COUNT = {"countOnly": "true"}
"""What ``api.get_count_only`` adds to the query of ``data/v1/get``."""


def _get(
    issue: int, case: str, codes: str, settles: str, *, count: bool = True, **query: Any
) -> Request:
    """A request of ``data/v1/get`` for ``codes``, e.g. ``"C/A/HS"``, a count by default."""
    params = upstream_query(GET_NAMES, **query)
    return Request(
        issue, "get", case, f"/{GET}/{codes}", {**params, **COUNT} if count else params, True,
        settles,
    )  # fmt: skip


def _every_reporter(issue: int, codes: str, year: str, settles: str, **query: Any) -> Request:
    """A count of ``data/v1/get`` over every reporter, exports to the World, in ``year``."""
    cl_code = codes.rsplit("/", 1)[1].lower()
    flow = query.get("flow_code", "X")
    case = f"count_cl_code_{cl_code}_{year}"
    if flow != "X":
        case = f"count_flow_code_{flow.lower()}_{year}"
    query = {"period": year, "partner_code": "0", "cmd_code": "TOTAL", "flow_code": "X", **query}
    return _get(issue, case, codes, settles, **query)


def _tools(issue: int, wrapper: str, case: str, codes: str, settles: str, **query: Any) -> Request:
    """A request of one of the Tools, ``get_trade_balance`` or ``get_bilateral_data``."""
    endpoint, names = (
        (TRADE_BALANCE, TRADE_BALANCE_NAMES)
        if wrapper == "get_trade_balance"
        else (BILATERAL, BILATERAL_NAMES)
    )
    return Request(
        issue, wrapper, case, f"/{endpoint}/{codes}", upstream_query(names, **query), True,
        settles,
    )  # fmt: skip


def _world_share(
    issue: int, case: str, codes: str, settles: str, *, server_error: bool = False, **query: Any
) -> Request:
    """A request of ``public/v1/getWorldShare``, sent without the key."""
    return Request(
        issue, "get_world_share", case, f"/{WORLD_SHARE}/{codes}",
        upstream_query(WORLD_SHARE_NAMES, **query), False, settles, server_error,
    )  # fmt: skip


TARIFF_LINE = {
    "reporterCode": "757",
    "period": "2023",
    "partnerCode": "76",
    "cmdCode": "090111",
    "flowCode": "M",
}
"""Switzerland's 2023 imports from Brazil of coffee, not roasted, not decaffeinated, HS
``090111``: a narrow query of tariff lines that should hold rows, in the spec's names."""

SERVICES: dict[str, Any] = {
    "reporter_code": "757",
    "period": "2023",
    "partner_code": "0",
    "cmd_code": "200",
    "flow_code": "X",
}
"""Switzerland's 2023 service exports to the World, ``200`` the total of ``EB10``: the query of
the recorded counts of ``mosCode`` ``0`` and ``1``."""

TOOLS_CH_WORLD = {"reporter_code": "757", "period": "2023", "partner_code": "0"}
"""Switzerland and the World in 2023, the query of the recorded ``getTradeBalance`` answers."""

TOOLS_CH_US = {"reporter_code": "757", "period": "2023", "partner_code": "842"}
"""Switzerland and the USA in 2023, the query of the recorded ``getBilateralData`` answers."""

EDITIONS = (
    ("C/A/H0", "1995"),
    ("C/A/H1", "2000"),
    ("C/A/H2", "2005"),
    ("C/A/H3", "2010"),
    ("C/A/H4", "2015"),
    ("C/A/H5", "2020"),
    ("C/A/S1", "1970"),
    ("C/A/S2", "1980"),
    ("C/A/S3", "1990"),
    ("C/A/BE", "2015"),
)
"""The goods classifications counted 0 for Switzerland's 2023, each with a year it was in use:
an HS edition before the next one came in, as Switzerland's datasets of 2010 to 2023 name
``H3`` to ``H6``; a revision of SITC before the next; BEC in a year of HS ``H4``."""

REQUESTS: tuple[Request, ...] = (
    Request(
        24, "get_tariffline", "ch_coffee_imports_from_brazil_2023",
        "/data/v1/getTariffline/C/A/HS", TARIFF_LINE, True,
        'whether the free key reaches getTariffline, or the spec\'s HTTP 403 "User not allowed"',
    ),
    Request(
        24, "get_tariffline", "count_ch_coffee_imports_from_brazil_2023",
        "/data/v1/getTariffline/C/A/HS", {**TARIFF_LINE, **COUNT}, True,
        "whether countOnly counts tariff lines, so that a task can count first",
    ),
    Request(
        24, "get_da_tariffline", "ch_2023", "/data/v1/getDaTariffline/C/A/HS",
        {"reporterCode": "757", "period": "2023"}, True,
        "whether the free key reaches getDaTariffline",
    ),
    _get(
        31, "ch_exports_freq_code_a_period_202301", "C/A/HS",
        "what data/v1/get answers to a month with freqCode A: data, none or a refusal",
        count=False, **{**CH_EXPORTS, "period": "202301", "breakdown_mode": "classic"},
    ),
    _get(
        31, "ch_exports_freq_code_m_period_2023", "C/M/HS",
        "what data/v1/get answers to a year with freqCode M: its months, none or a refusal",
        count=False, **{**CH_EXPORTS, "breakdown_mode": "classic"},
    ),
    _get(
        76, "count_ch_exports_2023_cmd_code_all", "C/A/HS",
        "whether data/v1/get takes cmdCode=ALL, and how its count compares with TOTAL's 32",
        **{**CH_EXPORTS, "cmd_code": "ALL"},
    ),
    Request(
        28, "get", "count_cl_code_h6_tried_again", f"/{GET}/C/A/H6",
        {**upstream_query(GET_NAMES, **CH_EXPORTS), **COUNT}, True,
        "whether H6 still answers HTTP 500, or counts rows", server_error=True,
    ),
    *(
        _get(
            26, f"count_services_eb10_mos_code_{mode}", "S/A/EB10",
            f"whether mosCode={mode} filters, beside the recorded 0 (1 row) and 1 (none)",
            **SERVICES, mos_code=mode,
        )
        for mode in ("2", "3", "4")
    ),
    *(
        _every_reporter(
            29, codes, year, f"whether {codes[4:]} answers rows over every reporter in {year}"
        )
        for codes, year in EDITIONS
    ),
    _get(
        29, "count_cl_code_eb_2020", "S/A/EB",
        "whether EB answers rows over every reporter in 2020, 200 its total",
        period="2020", partner_code="0", cmd_code="200", flow_code="X",
    ),
    _get(
        29, "count_cl_code_eb10s_2020", "S/A/EB10S",
        "whether EB10S answers rows over every reporter in 2020, S its total",
        period="2020", partner_code="0", cmd_code="S", flow_code="X",
    ),
    *(
        _every_reporter(
            29, "C/A/HS", "2020", f"whether flowCode {flow} answers rows over every reporter",
            flow_code=flow,
        )
        for flow in ("MIF", "XIF")
    ),
    *(
        _tools(
            29, "get_trade_balance", f"ch_world_2023_cl_code_{cl_code.lower()}",
            f"{type_code}/A/{cl_code}", f"whether getTradeBalance answers {cl_code}",
            **TOOLS_CH_WORLD, cmd_code=total, breakdown_mode="classic",
        )
        for type_code, cl_code, total in (("C", "BE4", "TOTAL"), ("C", "BE5", "TOTAL"),
                                          ("S", "EBSDMX", "S"))
    ),
    *(
        _tools(
            29, "get_bilateral_data", f"ch_us_exports_2023_cl_code_{cl_code.lower()}",
            f"{type_code}/A/{cl_code}", f"whether getBilateralData answers {cl_code}",
            **TOOLS_CH_US, cmd_code=total, flow_code="X",
        )
        for type_code, cl_code, total in (("C", "BE4", "TOTAL"), ("C", "BE5", "TOTAL"),
                                          ("S", "EBSDMX", "S"))
    ),
    Request(
        29, "get_da", "ch_2023_cl_code_be5", f"/{GET_DA}/C/A/BE5",
        upstream_query(GET_DA_NAMES, reporter_code="757", period="2023"), True,
        "whether getDa answers BE5, which its spec lists",
    ),
    _tools(
        30, "get_bilateral_data", "ch_us_imports_2023", "C/A/HS",
        "what getBilateralData answers to flowCode M, recorded so far with X alone",
        **TOOLS_CH_US, cmd_code="TOTAL", flow_code="M",
    ),
    _tools(
        30, "get_trade_balance", "ch_world_2023_ag2_aggregate_by_cmd_code", "C/A/HS",
        "whether getTradeBalance aggregates by aggregateBy, as data/v1/get answers -2 and GG",
        **TOOLS_CH_WORLD, cmd_code="AG2", aggregate_by="cmdCode", breakdown_mode="classic",
    ),
    _tools(
        30, "get_trade_balance", "ch_world_2023_breakdown_mode_plus", "C/A/HS",
        "what getTradeBalance answers to breakdownMode=plus, never sent so far",
        **TOOLS_CH_WORLD, cmd_code="TOTAL", breakdown_mode="plus",
    ),
    _tools(
        30, "get_trade_balance", "ch_world_2023", "C/A/HS",
        "what getTradeBalance answers without includeDesc, its rows recorded with it alone",
        **TOOLS_CH_WORLD, cmd_code="TOTAL",
    ),
    _world_share(
        31, "ch_freq_code_a_period_202301", "C/A",
        "what getWorldShare answers to a month with freqCode A",
        reporter_code="757", period="202301",
    ),
    _world_share(
        31, "ch_freq_code_m_period_2023", "C/M",
        "what getWorldShare answers to a year with freqCode M",
        reporter_code="757", period="2023",
    ),
    _world_share(
        28, "ch_recent_tried_again", "C/A",
        "whether period=recent still answers HTTP 500, or rows", server_error=True,
        reporter_code="757", period="recent",
    ),
    _world_share(
        75, "every_reporter_every_period", "C/A",
        "whether getWorldShare cuts an answer of every reporter and period at 500 rows",
    ),
)  # fmt: skip
"""Each request of a run, in the order it is sent: the tariff-line probes, the keyed
recordings, then the keyless ones."""

LIMIT = 39
"""The most requests a run sends, each once: ``REQUESTS``."""

KEYED = 35
"""The requests that send the key: the three probes and 32 recordings."""

KEYLESS = 4
"""The requests of the public operation, without the key."""


class Stop(Exception):
    """The run ends here: its limit, or an answer after which no request is sent."""


@dataclasses.dataclass(frozen=True)
class Outcome:
    """What one answer holds, as a line and a manifest row show it.

    Attributes:
        status: Its HTTP status.
        count: Upstream's ``count``, where the body holds one.
        rows: The rows of ``data``, where it is a list.
        detail: Upstream's message where it refused or failed, at most ``DETAIL`` characters.
    """

    status: int
    count: int | None
    rows: int | None
    detail: str


DETAIL = 160
"""The most characters of upstream's message a line shows."""


def _message(body: object) -> str:
    """Upstream's message in a body: ``error``, its own ``error``, or the gateway's ``message``."""
    if not isinstance(body, dict):
        return ""
    error = body.get("error")
    if isinstance(error, dict):
        error = error.get("error")
    text = error if isinstance(error, str) and error else body.get("message")
    text = text if isinstance(text, str) else ""
    details = body.get("details")
    notes = [
        str(item.get("errorMessage") or item.get("ErrorMessage"))
        for item in (details if isinstance(details, list) else [])
        if isinstance(item, dict) and (item.get("errorMessage") or item.get("ErrorMessage"))
    ]
    words = f"{text} ({'; '.join(notes)})" if notes else text
    return " ".join(words.split())[:DETAIL]


def outcome_of(response: httpx.Response) -> Outcome:
    """The status, ``count``, the rows of ``data`` and upstream's message of one answer."""
    try:
        body: object = response.json()
    except ValueError:
        body = None
    count = body.get("count") if isinstance(body, dict) else None
    data = body.get("data") if isinstance(body, dict) else None
    return Outcome(
        status=response.status_code,
        count=count if isinstance(count, int) and not isinstance(count, bool) else None,
        rows=len(data) if isinstance(data, list) else None,
        detail=_message(body),
    )


def ends_the_run(request: Request, response: httpx.Response) -> str | None:
    """Why no request follows this answer, or ``None``: the stops of the module's docstring."""
    status = response.status_code
    if status == 429:
        return "HTTP 429, upstream's refusal of the pace"
    if status == 401:
        return "HTTP 401, the key refused"
    if status == 403 and "quota" in response.text.lower():
        return "HTTP 403 naming the quota"
    if status >= 500 and not request.server_error:
        return f"HTTP {status}, a server error that no request of the run probes"
    return None


def say(line: str) -> None:
    """Print the line at once, so that a run that stops leaves what it recorded."""
    print(line, flush=True)  # noqa: T201


class Run:
    """One networked run: its folder, and the requests it has sent.

    Attributes:
        directory: Where each answer is written as it arrives.
        sent: The requests sent so far.
        keyed: The requests sent so far with the key.
    """

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.sent = 0
        self.keyed = 0

    def send(self, request: Request) -> Outcome:
        """Send ``request`` once, keep its answer as its fixture, and read it.

        The limit is checked before the request, and the answer is kept before it is read,
        so that one the run stops at stays on disk.

        Raises:
            Stop: The limit is reached, or the answer ends the run.
            XippiosError: The client refused the request before sending it, or it failed in
                transit.
            ValueError: An answer ``send_once`` or core's fixture refuses after the request:
                a body over core's bound, a 1xx or 3xx status, a binary body or a secret.
        """
        if self.sent >= LIMIT:
            raise Stop(f"the limit of {LIMIT} requests, {self.sent} sent")
        keyless: dict[str, Any] = {} if request.keyed else {"auth": None}
        self.sent += 1
        self.keyed += request.keyed
        response = send_once(client, request.path, params=request.params, **keyless)
        target = fixture_path(self.directory, request.wrapper, request.case)
        kept = write_fixture(fixture_from_response(response), target)
        outcome = outcome_of(response)
        row = (
            self.sent,
            f"#{request.issue}",
            f"{request.wrapper}/{request.case}.json",
            "key" if request.keyed else "no key",
            outcome.status,
            response.headers.get("content-type", "") or "-",
            len(response.content),
            "-" if outcome.count is None else outcome.count,
            "-" if outcome.rows is None else outcome.rows,
            kept.recorded_at,
        )
        with (self.directory / "manifest.tsv").open("a", encoding="utf-8") as manifest:
            manifest.write("\t".join(str(value) for value in row) + "\n")
        counted = "" if outcome.count is None else f", count {outcome.count}"
        rows = "" if outcome.rows is None else f", {outcome.rows} rows"
        detail = f": {outcome.detail}" if outcome.detail and outcome.status != 200 else ""
        say(
            f"{self.sent}/{LIMIT} #{request.issue} {request.wrapper}/{request.case}: "
            f"HTTP {outcome.status}{counted}{rows}, {len(response.content):,} bytes{detail}"
        )
        reason = ends_the_run(request, response)
        if reason is not None:
            raise Stop(reason)
        return outcome


def main(argv: Sequence[str] | None = None) -> int:
    """Run once, keeping every answer in the folder ``--keep`` names; a line each."""
    parser = argparse.ArgumentParser(
        description="Record what UN Comtrade answers to the values the package accepts."
    )
    parser.add_argument(
        "--keep", type=Path, required=True, help="run once, keeping every answer in this folder"
    )
    args = parser.parse_args(argv)
    if API_KEY_ENV not in os.environ:
        raise SystemExit(f"{API_KEY_ENV} is not set; nothing was sent")
    args.keep.mkdir(parents=True, exist_ok=True)
    try:
        (args.keep / "manifest.tsv").touch(exist_ok=False)
    except FileExistsError:
        raise SystemExit(f"{args.keep} holds a run already; nothing was sent") from None
    say(
        f"sending at most {LIMIT} requests to {BASE_URL} through xippios-comtrade's client, "
        f"each once: {KEYED} with the key, {KEYLESS} without; {LIMIT} attempts at most"
    )
    run = Run(args.keep)
    try:
        for request in REQUESTS:
            run.send(request)
    except (Stop, XippiosError, ValueError) as error:
        say(
            f"stopped after {run.sent} requests, {run.keyed} with the key: "
            f"{type(error).__name__}: {error}"
        )
        return 1
    say(f"sent {run.sent} requests, {run.keyed} with the key")
    return 0


if __name__ == "__main__":
    sys.exit(main())
