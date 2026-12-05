- `get_tariffline_data` and `get_tariffline_availability` wrap UN Comtrade's keyed
  `getTariffline` and `getDaTariffline`: the tariff lines as each reporter files them, up to
  12 periods a call with `include_desc` and `max_records`, and their datasets with the
  publication dates. No count comes first, since `countOnly` does not count tariff lines, so
  `meta.total` stays `None`, an answer of `max_records` or 100,000 rows notes that the query
  may hold more, and `cl_code="H6"`, answered with HTTP 500, is refused before the call.
  (https://github.com/xippios/sdk-comtrade/issues/24)
