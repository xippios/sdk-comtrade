"""Record what UN Comtrade answers where no recording shows it, each request once.

The package accepts values that no recording shows upstream answering with rows, and UN
Comtrade documents operations that no task wraps yet. One run asks each once and keeps its
answer as a fixture, ``REQUESTS`` in this order, none of them a request that a recording
under ``tests/fixtures/`` answers already. ``REQUESTS`` holds one run's, which its own
recordings answer once it ran, until a next run replaces them. These are the first requests
of four operations, ``data/v1/getSUV``, ``data/v1/getTradeMatrix``, ``data/v1/getMBS`` and
``public/v1/getMBS`` (https://github.com/xippios/sdk-comtrade/issues/43):

- 4 with the key, for rows: ``getSUV`` for the unit values of ``010121`` and ``090111`` in
  2022; ``getTradeMatrix`` for Switzerland's 2023 exports to the World, their total and the
  ten one-digit codes; and ``getMBS`` for the USA and Japan in 2022, in its table ``T35`` and
  in ``T38``.
- 3 without the key, on ``public/v1/getMBS``: the query of ``T35`` that the keyed operation
  is asked; June 2022 by ``period``, whose month the document words as ``YYYYMM`` while its
  example row holds ``202252``; and the year 2022 without ``series_type``, which this
  document alone leaves optional.
- 4 with the key: ``getSUV`` for June 2022, since its document takes ``freqCode`` ``M`` and
  words ``period`` as a year; then what the document of each keyed operation excludes, for
  its refusal: the flow ``RX`` on ``getSUV``, which lists ``M`` and ``X``, the classification
  ``HS`` on ``getTradeMatrix``, which lists ``TM`` alone, and ``getMBS`` without
  ``series_type``, which it requires.
- 1 with the key, last: ``data/v1/get`` in the classification ``TM`` for the query of the
  trade matrix, for whether the two answer the same rows.

That is ``LIMIT``, 12 requests: ``KEYED``, 9, with the key, and ``KEYLESS``, 3, without it. A
run that sends the key checks ``COMTRADE_API_KEY`` by name before it starts and never reads
it. Each request is sent by core's ``send_once`` through this package's client: once, never
retried, never answered from the cache and never stored in it (sdk-core ADR-0066, decision 3).
So a run makes at most 12 attempts, 9 of them calls of the key's daily quota. No wrapper of
the four operations exists before their recordings, so each request takes its path and its
parameters' names from ``docs/upstream/apidocs/``, in the document's order.

None of the four operations documents ``maxRecords``, so each request is narrow by its own
parameters, a year or a month with its products or its areas. An answer is kept whole up to
core's bound of 32 MiB, and its line gives its bytes: one whose file passes the 256 KiB that
CI takes stays in the folder and is no fixture.

The run waits ``PACE``, 3 s, after each answer before it sends the next request, whatever
pace the client keeps of its own: an HTTP 429 was stored 0.26 s after a slow answer.

``--keep DIR`` runs it once: each answer is written to DIR as it arrives, as the fixture
``<wrapper>/<case>.json`` that core's ``write_fixture`` lays out, so that a fixture the
package keeps is copied to ``tests/fixtures/`` as it stands, with its line in
``manifest.tsv``: its number, the issue it answers, the fixture, whether the key was sent,
the status, the content type, the bytes, upstream's ``count``, the rows of ``data`` and the
time it was recorded. The run stops after the answer that ends it, which it keeps: HTTP 429,
an HTTP 401 to a request sent with the key, an HTTP 403 that names the quota, or a 5xx, but
the HTTP 500 that a request probes (``Request.probes_500``), as each request of the four
operations does: UN Comtrade answers some values with it while it serves the others. It
stops at a failure in transit, at an answer it cannot keep and at ``LIMIT``, and is not sent
again: a folder that holds a manifest is refused. An empty answer and a refusal are answers,
kept, and the run goes on, and so is an HTTP 403 that names no quota, such as the "User not
allowed" that the spec gives ``getTradeMatrix`` for a free key not on its allow-list, and an
HTTP 401 or 403 to a request sent without the key, which says that its operation needs one.
A run that met no stop ends with ``sent 12 requests`` and returns 0, an HTTP 500 it went on
after or a refusal among its answers, so the status of each is read from the manifest. An
HTTP 401 to any request with the key ends the run, even where it means that one operation is
closed to the key.

Run from the repository root, with ``COMTRADE_API_KEY`` set::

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

from xippios.comtrade._client import API_KEY_ENV, BASE_URL, client
from xippios.comtrade.api.get import ENDPOINT as GET

GET_SUV = "data/v1/getSUV"
GET_TRADE_MATRIX = "data/v1/getTradeMatrix"
GET_MBS = "data/v1/getMBS"
PUBLIC_GET_MBS = "public/v1/getMBS"


@dataclasses.dataclass(frozen=True)
class Request:
    """One request of a run and the fixture its answer is kept as.

    Attributes:
        issue: The public issue of sdk-comtrade whose question the answer settles, e.g. 43.
        wrapper: The fixture's directory, the wrapper of its operation or the name that its
            wrapper takes (conventions §10), e.g. ``"get_suv"``, or ``"public_get_mbs"`` for
            a wrapper of ``api/public.py``.
        case: The fixture's name, e.g. ``"horses_and_coffee_2022"``.
        path: The request's path, e.g. ``"/data/v1/getSUV/C/A/HS"``.
        params: Its query, in upstream's spelling and order.
        keyed: Whether the key is sent; the public operations go without it.
        settles: What its answer settles.
        probes_500: Whether HTTP 500 is an answer it probes, one that answered its value or
            its breadth before, or that an operation never recorded may give: that answer is
            kept and the run goes on; another 5xx ends the run.
    """

    issue: int
    wrapper: str
    case: str
    path: str
    params: dict[str, str]
    keyed: bool
    settles: str
    probes_500: bool = False


HORSES_AND_COFFEE = {"period": "2022", "cmdCode": "010121,090111"}
"""The unit values of ``010121``, purebred horses, and ``090111``, coffee, in 2022: the
product and the year of the document's example row, and a second product beside it. ``getSUV``
takes no reporter, so the products and the year narrow it."""

CH_EXPORTS_BY_SECTION = {
    "reporterCode": "757", "period": "2023", "partnerCode": "0",
    "cmdCode": "TOTAL,0,1,2,3,4,5,6,7,8,9", "flowCode": "X",
}  # fmt: skip
"""Switzerland's 2023 exports to the World: ``TOTAL``, which ``data/v1/get`` counts once in
``TM`` (``tests/fixtures/get/count_cl_code_tm.json``), and the ten one-digit codes, since the
document of ``getTradeMatrix`` words its ``cmdCode`` as a code of the classification ``S3``."""

US_AND_JP_2022 = {"year": "2022", "country_code": "842,392"}
"""The USA in 2022, the area and the year of the document's example row, and Japan, which has
a currency to convert in ``T38``, the table of conversion factors."""

T35 = {"series_type": "T35.A.V.$", **US_AND_JP_2022}
T38 = {"series_type": "T38.A.CF.", **US_AND_JP_2022}
NO_SERIES_TYPE = {**US_AND_JP_2022, "period_type": "A"}


def _get_suv(case: str, settles: str, *, freq_code: str = "A", **changed: str) -> Request:
    """A keyed request of ``getSUV`` for ``HORSES_AND_COFFEE``, its query as ``changed``."""
    return Request(
        43, "get_suv", f"horses_and_coffee_{case}", f"/{GET_SUV}/C/{freq_code}/HS",
        {**HORSES_AND_COFFEE, **changed}, True, settles, probes_500=True,
    )  # fmt: skip


def _get_mbs(case: str, params: dict[str, str], settles: str, *, keyed: bool) -> Request:
    """A request of ``getMBS`` for the USA and Japan, the keyed one or its keyless twin."""
    wrapper, endpoint = ("get_mbs", GET_MBS) if keyed else ("public_get_mbs", PUBLIC_GET_MBS)
    return Request(
        43, wrapper, f"us_and_jp_{case}", f"/{endpoint}", params, keyed, settles,
        probes_500=True,
    )  # fmt: skip


REQUESTS: tuple[Request, ...] = (
    _get_suv("2022", "whether the key reaches getSUV, and the shape of its rows"),
    Request(
        43, "get_trade_matrix", "ch_exports_2023_by_section", f"/{GET_TRADE_MATRIX}/C/A/TM",
        CH_EXPORTS_BY_SECTION, True,
        "whether the key reaches getTradeMatrix, and the shape of its rows", probes_500=True,
    ),
    _get_mbs("2022_t35", T35, "whether the key reaches getMBS, and the rows of T35", keyed=True),
    _get_mbs("2022_t38", T38, "the rows of T38, the conversion factors", keyed=True),
    _get_mbs(
        "2022_t35", T35, "whether the keyless getMBS answers what the keyed one does", keyed=False
    ),
    _get_mbs(
        "202206_t35",
        {"series_type": "T35.M.V.$", "country_code": "842,392", "period": "202206"},
        "whether period takes a month as YYYYMM, and the rows of a month", keyed=False,
    ),
    _get_mbs(
        "2022_no_series_type", NO_SERIES_TYPE,
        "what the keyless getMBS answers without series_type, optional there", keyed=False,
    ),
    _get_suv(
        "202206", "whether getSUV takes a month, its period worded as a year",
        freq_code="M", period="202206",
    ),
    _get_suv(
        "2022_flow_code_rx", "how getSUV refuses a flow that its document does not list",
        flowCode="RX",
    ),
    Request(
        43, "get_trade_matrix", "ch_exports_2023_cl_code_hs", f"/{GET_TRADE_MATRIX}/C/A/HS",
        {**CH_EXPORTS_BY_SECTION, "cmdCode": "TOTAL"}, True,
        "how getTradeMatrix refuses a classification other than TM", probes_500=True,
    ),
    _get_mbs(
        "2022_no_series_type", NO_SERIES_TYPE,
        "how the keyed getMBS refuses a query without series_type, required there", keyed=True,
    ),
    Request(
        43, "get", "ch_exports_2023_by_section_cl_code_tm", f"/{GET}/C/A/TM",
        CH_EXPORTS_BY_SECTION, True,
        "whether data/v1/get answers in TM the rows that getTradeMatrix answers",
    ),
)  # fmt: skip
"""Each request of a run, in its order: the rows of the four operations first, so that a run
which stops early has kept them, then a month of unit values and the refusals. ``data/v1/get``
comes last: it is compared with the trade matrix, no new wrapper needs it, and it alone probes
no HTTP 500, so its own leaves no other request unsent."""

LIMIT = 12
"""The most requests a run sends, each once: ``REQUESTS``."""

KEYED = 9
"""The requests that send the key: those of the Comtrade product, ``data/v1``."""

KEYLESS = 3
"""The requests without the key: those of the Public product, ``public/v1``."""

PACE = 3.0
"""The seconds the run waits after an answer before its next request, more than the 2.0 s
apart at which none of ten calls drew an HTTP 429 (``docs/upstream/OBSERVED.md``, "Calls
spaced 1.0 s apart draw HTTP 429")."""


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
    if status == 401 and request.keyed:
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
        description="Record what UN Comtrade answers where no recording shows it."
    )
    parser.add_argument(
        "--keep", type=Path, required=True, help="run once, keeping every answer in this folder"
    )
    args = parser.parse_args(argv)
    if KEYED and API_KEY_ENV not in os.environ:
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
