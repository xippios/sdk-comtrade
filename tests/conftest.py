import dataclasses

import pytest

from xippios.comtrade import _client

# Core's plugin keeps the default run offline and free of real keys (sdk-core ADR-0035),
# runs anyio tests on asyncio and serves the family check in tests/test_family.py; it reads
# the key's variable from ENV_VARS in _client.py and sets it to its placeholder.
pytest_plugins = ["xippios.core.testing.plugin"]


@pytest.fixture(autouse=True)
def _no_gap(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """The package's client waits no gap after an answer and no backoff before a retry in a
    test answered from memory; a test marked ``rate_limited`` or ``live`` keeps both.

    Core's plugin switches its own limiter and the quota policy's pause off, and no wait of the
    package's own (sdk-core ADR-0037).
    """
    if any(request.node.get_closest_marker(name) for name in ("live", "rate_limited")):
        return
    monkeypatch.setattr(_client, "answer_gap", _client.AnswerGap(0.0))
    at_once = dataclasses.replace(_client.client.config.retry, backoff_base=0.0)
    monkeypatch.setattr(
        _client.client, "config", dataclasses.replace(_client.client.config, retry=at_once)
    )
