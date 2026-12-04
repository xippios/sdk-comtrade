"""UN Comtrade's limits and the words of the refusals they cause (conventions §5).

A query over upstream's per-call record limit is refused with core's
``xippios.core.QueryTooLarge`` (sdk-core ADR-0053), which ``get_data``'s count first,
core's ``fetch_counted``, raises with the count, the limit and ``NARROW``. ``SERIES`` is the
ceiling of ``get_data``'s periods, which it sends in calls of ``MAX_PERIODS``.
"""

from xippios.core import Ceiling

from xippios.comtrade._client import SOURCE

__all__ = ["MAX_PERIODS", "MCP_SERIES_PERIODS", "NARROW", "RECORD_LIMIT", "SERIES", "over_mcp"]


def over_mcp(task: str) -> str:
    """How a refusal names the MCP tool of a task it points to, after the task's name.

    Conventions §8: an error a tool can return that names another task, the one to call
    instead or the list task that lists the codes, names that task's tool too, e.g.
    ``list_reporters (over MCP, the tool comtrade_list_reporters)``.

    Args:
        task: The task's name in ``tasks.__all__``, e.g. ``"count_data"``.
    """
    return f"(over MCP, the tool {SOURCE}_{task})"


RECORD_LIMIT = 100_000
"""Most records ``data/v1/get`` returns per call on a Basic Individual (free) key.

``docs/upstream/help/subscriptions.md``: "Data API ... max 100K records per call" (250K on
premium). Above it upstream does not refuse: it answers HTTP 200 with the first 100,000
rows and an empty ``error`` (``docs/upstream/OBSERVED.md``, "Over 100,000 records the
answer is cut without a word"), so ``get_data`` counts first.
"""

MAX_PERIODS = 12
"""Most comma-separated values ``period`` takes in one call.

Not in the snapshot; upstream answers HTTP 400 ``Maximum number of periods is 12`` to a
13th (``tests/fixtures/get/count_13_periods.json``).
"""


NARROW = (
    "The count was sent and no data fetched. "
    f"Split by period (max {MAX_PERIODS} per call), then by reporter, then raise the "
    "aggregation level (for example cmd_code 'AG2' instead of 'AG6'), and check each part "
    f"with count_data {over_mcp('count_data')}."
)
"""What closes ``QueryTooLarge`` after ``get_data``'s count: core's ``narrow``.

Its first sentence says what was sent, as a refusal after a request of the call does
(conventions §5; sdk-core ADR-0054, amendment 2026-11-22), the rest what narrows the query.
"""


MCP_SERIES_PERIODS = 24
"""The periods of one ``get_data`` call that the entry point ``xippios-comtrade-mcp`` starts with.

Two calls of ``MAX_PERIODS``, a monthly series of two years as conventions §4 gives the MCP
server's ceiling, which one tool call fetches in at most 5 requests: the classification file
of a product code, without the key, and a keyed count and a keyed data request for each call.
``--split-periods`` sets another, from 1 to ``SERIES.most``.
"""

SERIES = Ceiling(
    120,
    unit="periods",
    mcp=MCP_SERIES_PERIODS,
    option="--split-periods",
    help=(
        f"comtrade_get_data sends a keyed count and a keyed data request for each "
        f"{MAX_PERIODS} periods, so {MCP_SERIES_PERIODS} periods take at most "
        f"{2 * MCP_SERIES_PERIODS // MAX_PERIODS + 1} requests"
    ),
    source=SOURCE,
)
"""The most periods one ``get_data`` call takes, core's ``Ceiling`` (conventions §4).

120 in Python and over HTTP, ten calls of ``MAX_PERIODS``, each counted and fetched, so at
most 21 requests; ``MCP_SERIES_PERIODS`` on the MCP server, whose ``--split-periods`` sets
another from 1 to 120 through the tool set's hooks, ``tasks.mcp_add_options`` and
``tasks.mcp_apply_options`` (sdk-core ADR-0054). The ceiling in force, ``SERIES.value``, is the
process's: a Python or HTTP call made in the MCP server's process meets the MCP server's
ceiling too. ``count_data`` and ``get_trade_balance`` keep ``MAX_PERIODS``.
"""
