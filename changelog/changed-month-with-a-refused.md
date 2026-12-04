- `count_data`, `get_data`, `get_data_availability`, `get_metadata`, `get_trade_balance`,
  `get_bilateral_data` and `get_world_share` refuse a month with `freq_code="A"` and a year
  with `"M"` before the call, naming the frequency the period implies: UN Comtrade answers
  either with no row. (https://github.com/xippios/sdk-comtrade/issues/31)
