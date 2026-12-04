"""Record what UN Comtrade answers to the values the package accepts, each request once.

The package accepts values that no recording shows upstream answering with rows, and offers
variants that no recording covers. One run asks each once and keeps its answer as a fixture,
``REQUESTS`` in this order, none of them a request that a recording under ``tests/fixtures/``
answers already:

- 20 with the key on the classifications and flows that count 0 so far
  (https://github.com/xippios/sdk-comtrade/issues/29): thirteen counts of ``data/v1/get``,
  then ``BE4``, ``BE5`` and ``EBSDMX`` on both Tools and ``BE5`` on ``getDa``. Each count
  names its reporters, since the count of ``H0`` over every reporter answered HTTP 500. An
  HS edition or a SITC revision is counted for one reporter in a year it reported in that
  edition or revision, as ``EDITIONS`` gives each with its reason; a value that no recording
  ties to a reporter, ``BE``, ``EB``, ``EB10S``, ``MIF`` and ``XIF``, for the four reporters
  of ``FOUR_REPORTERS`` in 2020. A count of rows proves the value, and a count of 0 leaves it
  unproven, as a count of 0 over every reporter would. ``H0`` is not counted again: it
  answered HTTP 500 for one reporter as for every reporter, and the package refuses it;
- then 4 with the key: ``flowCode=M`` on ``getBilateralData`` and ``getTradeBalance`` with
  ``aggregateBy``, with ``breakdownMode=plus`` and without ``includeDesc``
  (https://github.com/xippios/sdk-comtrade/issues/30);
- then 4 without the key on ``public/v1/getWorldShare``: the month with ``A`` and the year
  with ``M`` (https://github.com/xippios/sdk-comtrade/issues/31), ``period=recent`` once more
  (https://github.com/xippios/sdk-comtrade/issues/28), and last neither ``reporterCode`` nor
  ``period`` (https://github.com/xippios/sdk-comtrade/issues/75).

That is ``LIMIT``, 28 requests: ``KEYED``, 24, with the key in ``COMTRADE_API_KEY``, which
the run checks by name before it starts and never reads, and ``KEYLESS``, 4, without it.
Each is sent by core's ``send_once`` through this package's client and its quota policy:
once, never retried, never answered from the cache and never stored in it (sdk-core
ADR-0066, decision 3). So a run makes at most 28 attempts, 24 of them keyed. Each query is
built as the package's wrappers build it, by their ``UPSTREAM_NAMES``.

The client spaces the starts of its requests 1.5 s apart, which leaves a request that
follows a slow answer closer to it: an HTTP 429 was stored 0.26 s after the slow HTTP 500
before it. So the run also waits ``PACE``, the client's 1.5 s, after each answer before it
sends the next request.

``--keep DIR`` runs it once: each answer is written to DIR as it arrives, as the fixture
``<wrapper>/<case>.json`` that core's ``write_fixture`` lays out, so that a fixture the
package keeps is copied to ``tests/fixtures/`` as it stands, with its line in
``manifest.tsv``: its number, the issue it answers, the fixture, whether the key was sent,
the status, the content type, the bytes, upstream's ``count``, the rows of ``data`` and the
time it was recorded. The run stops after the answer that ends it, which it keeps: HTTP 429,
HTTP 401, an HTTP 403 that names the quota, or a 5xx, but the HTTP 500 that a request
probes (``Request.probes_500``): the counts of #29, ``recent`` and the answer of every
reporter and every period, which ``H6``, ``H0`` and ``recent`` were answered with before. It
stops at a failure in transit, at an answer it cannot keep and at ``LIMIT``, and is not sent
again: a folder that holds a manifest is refused. An empty answer and a refusal are answers,
kept, and the run goes on. Run from the repository root, with the key in the environment::

    uv run python scripts/record_values.py --keep .local/record-values
"""

import argparse
import dataclasses
import os
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import httpx
from xippios.core import XippiosError
from xippios.core.testing import fixture_from_response, fixture_path, send_once, write_fixture

from xippios.comtrade._client import API_KEY_ENV, BASE_URL, RATE_LIMIT, client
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
        case: The fixture's name, e.g. ``"count_cl_code_h1_ch_2000"``.
        path: The request's path, e.g. ``"/data/v1/get/C/A/H1"``.
        params: Its query, in upstream's spelling and order.
        keyed: Whether the key is sent; the public operations go without it.
        settles: What its answer settles.
        probes_500: Whether HTTP 500 is an answer it probes, one that answered its value or
            its breadth before: that answer is kept and the run goes on; another 5xx ends
            the run.
    """

    issue: int
    wrapper: str
    case: str
    path: str
    params: dict[str, str]
    keyed: bool
    settles: str
    probes_500: bool = False


COUNT = {"countOnly": "true"}
"""What ``api.get_count_only`` adds to the query of ``data/v1/get``."""


def _count(case: str, codes: str, settles: str, **query: Any) -> Request:
    """A count of #29 on ``data/v1/get`` for ``codes``, e.g. ``"C/A/H0"``, to the World.

    It probes HTTP 500, which answered ``H6`` and ``H0`` before.
    """
    params = upstream_query(GET_NAMES, **{"partner_code": "0", **query})
    return Request(
        29, "get", case, f"/{GET}/{codes}", {**params, **COUNT}, True, settles, probes_500=True
    )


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
    issue: int, case: str, codes: str, settles: str, *, probes_500: bool = False, **query: Any
) -> Request:
    """A request of ``public/v1/getWorldShare``, sent without the key."""
    return Request(
        issue, "get_world_share", case, f"/{WORLD_SHARE}/{codes}",
        upstream_query(WORLD_SHARE_NAMES, **query), False, settles, probes_500,
    )  # fmt: skip


TOOLS_CH_WORLD = {"reporter_code": "757", "period": "2023", "partner_code": "0"}
"""Switzerland and the World in 2023, the query of the recorded ``getTradeBalance`` answers."""

TOOLS_CH_US = {"reporter_code": "757", "period": "2023", "partner_code": "842"}
"""Switzerland and the USA in 2023, the query of the recorded ``getBilateralData`` answers."""

EDITIONS = (
    ("H1", "757", "ch", "2000",
     "Switzerland's dataset of 2000, a year of HS 1996 before HS 2002, by the editions it "
     "reported from their first year in 2012, 2017 and 2022"),
    ("H2", "368", "iq", "2023",
     "Iraq's dataset of 2023, which getDa names H2 (tests/fixtures/get_da/all_reporters_2023)"),
    ("H3", "757", "ch", "2010",
     "Switzerland's dataset of 2010, which getDa names H3 (tests/fixtures/get_da/ch_13_periods)"),
    ("H4", "757", "ch", "2015", "Switzerland's dataset of 2015, which getDa names H4 (the same)"),
    ("H5", "757", "ch", "2020", "Switzerland's dataset of 2020, which getDa names H5 (the same)"),
    ("S1", "757", "ch", "1970",
     "Switzerland's dataset of 1970, which getWorldShare lists, before HS, under SITC Rev. 1"),
    ("S2", "757", "ch", "1980",
     "Switzerland's dataset of 1980, which getWorldShare lists, before HS, under SITC Rev. 2"),
    ("S3", "757", "ch", "1990",
     "Switzerland's dataset of 1990, a year of SITC Rev. 3, as S4 answered Switzerland's 2023 "
     "when it was the revision in use"),
)  # fmt: skip
"""The HS editions and SITC revisions counted 0 for Switzerland's 2023, each with one reporter
and a year it reported in that edition or revision, and the reason: its classification code,
the reporter's code, the fixture's word for it, the year, and why it holds rows. ``H0`` is
not among them: it answered HTTP 500 for Switzerland's 1995 as for every reporter."""

FOUR_REPORTERS = "757,842,276,156"
"""Switzerland, the USA, Germany and China: the reporters of a count of a value that no
recording ties to a reporter, ``BE``, ``EB``, ``EB10S``, ``MIF`` and ``XIF``, so that a value
any of them reports counts rows, without the breadth of every reporter."""

CHECKS = (
    ("count_cl_code_be_four_reporters_2020", "C/A/BE", {"cmd_code": "TOTAL"},
     "whether BE, BEC as the spec names it, answers rows for four reporters in 2020"),
    ("count_cl_code_eb_four_reporters_2020", "S/A/EB", {"cmd_code": "200"},
     "whether EB, combined EBOPS, answers rows for four reporters in 2020, 200 its total"),
    ("count_cl_code_eb10s_four_reporters_2020", "S/A/EB10S", {"cmd_code": "S"},
     "whether EB10S answers rows for four reporters in 2020, S its total"),
    ("count_flow_code_mif_four_reporters_2020", "C/A/HS",
     {"cmd_code": "TOTAL", "flow_code": "MIF"},
     "whether flowCode MIF answers rows for four reporters in 2020"),
    ("count_flow_code_xif_four_reporters_2020", "C/A/HS",
     {"cmd_code": "TOTAL", "flow_code": "XIF"},
     "whether flowCode XIF answers rows for four reporters in 2020"),
)  # fmt: skip
"""The counts of the values that no recording ties to a reporter, each with what it settles."""

REQUESTS: tuple[Request, ...] = (
    *(
        _count(
            f"count_cl_code_{cl_code.lower()}_{word}_{year}", f"C/A/{cl_code}",
            f"whether {cl_code} answers rows for {why}",
            reporter_code=reporter, period=year, cmd_code="TOTAL",
        )
        for cl_code, reporter, word, year, why in EDITIONS
    ),
    *(
        _count(case, codes, settles, reporter_code=FOUR_REPORTERS, period="2020", **query)
        for case, codes, query, settles in CHECKS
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
        "whether period=recent still answers HTTP 500, or rows", probes_500=True,
        reporter_code="757", period="recent",
    ),
    _world_share(
        75, "every_reporter_every_period", "C/A",
        "whether getWorldShare cuts an answer of every reporter and period at 500 rows, or "
        "fails at its breadth", probes_500=True,
    ),
)  # fmt: skip
"""Each request of a run, in the order it is sent: #29's checks, #30's keyed recordings, then
the keyless ones, the answer of every reporter and every period last."""

LIMIT = 28
"""The most requests a run sends, each once: ``REQUESTS``."""

KEYED = 24
"""The requests that send the key: #29's 20 and #30's 4."""

KEYLESS = 4
"""The requests of the public operation, without the key."""

PACE = 60 / RATE_LIMIT.per_minute
"""The seconds the run waits after an answer before its next request: the client's 1.5 s,
which its limiter counts from the start of the request before."""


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
    if status >= 500 and not (status == 500 and request.probes_500):
        return f"HTTP {status}, a server error that this request does not probe"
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
        answered: When the last answer came back, by ``time.monotonic``, or ``None``.
    """

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.sent = 0
        self.keyed = 0
        self.answered: float | None = None

    def send(self, request: Request) -> Outcome:
        """Send ``request`` once, keep its answer as its fixture, and read it.

        The limit is checked before the request, which waits ``PACE`` after the answer before
        it, and the answer is kept before it is read, so that one the run stops at stays on
        disk.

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
        if self.answered is not None:
            time.sleep(max(0.0, self.answered + PACE - time.monotonic()))
        self.sent += 1
        self.keyed += request.keyed
        try:
            response = send_once(client, request.path, params=request.params, **keyless)
        finally:
            self.answered = time.monotonic()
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
