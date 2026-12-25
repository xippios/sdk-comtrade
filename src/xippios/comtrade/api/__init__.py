"""Endpoint wrappers for UN Comtrade.

Layer 1 of sdk-core ADR-0001: one module per upstream operation, named after it. A wrapper
takes the parameters as upstream names them (snake_cased), calls
``xippios.comtrade._client.client`` (with ``auth=None`` for the public reference files
and the public operations under ``public/v1``, so they never send the key) by
``get_answer`` and returns core's ``Answer``: the model from ``models.py`` that mirrors
the payload, with the time the answer was retrieved, which a task hands to its
``ResultMeta`` (sdk-core ADR-0037). No composition and no defaults beyond upstream's
own. The reference is the snapshot in ``docs/upstream/``. ``public`` is the module of the
Public product's keyless twins of ``data/v1/getMetadata``, ``data/v1/getDa``,
``data/v1/getDaTariffline`` and ``data/v1/getMBS``, whose wrappers carry the names of those
operations' wrappers (conventions §2): ``api.public.get_metadata`` beside
``api.get_metadata`` and ``api.public.get_da_tariffline`` beside ``api.get_da_tariffline``.
"""

from xippios.comtrade.api import public
from xippios.comtrade.api.get import get, get_count_only
from xippios.comtrade.api.get_bilateral_data import get_bilateral_data
from xippios.comtrade.api.get_comtrade_releases import get_comtrade_releases
from xippios.comtrade.api.get_da import get_da
from xippios.comtrade.api.get_da_tariffline import get_da_tariffline
from xippios.comtrade.api.get_live_update import get_live_update
from xippios.comtrade.api.get_mbs import get_mbs
from xippios.comtrade.api.get_metadata import get_metadata
from xippios.comtrade.api.get_suv import get_suv
from xippios.comtrade.api.get_tariffline import get_tariffline
from xippios.comtrade.api.get_trade_balance import get_trade_balance
from xippios.comtrade.api.get_trade_matrix import get_trade_matrix
from xippios.comtrade.api.get_world_share import get_world_share
from xippios.comtrade.api.preview import preview
from xippios.comtrade.api.preview_tariffline import preview_tariffline
from xippios.comtrade.api.reference import reference, reference_rows

__all__ = [
    "get",
    "get_bilateral_data",
    "get_comtrade_releases",
    "get_count_only",
    "get_da",
    "get_da_tariffline",
    "get_live_update",
    "get_mbs",
    "get_metadata",
    "get_suv",
    "get_tariffline",
    "get_trade_balance",
    "get_trade_matrix",
    "get_world_share",
    "preview",
    "preview_tariffline",
    "public",
    "reference",
    "reference_rows",
]
