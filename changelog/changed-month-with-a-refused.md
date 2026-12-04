- `count_data`, `get_data` and `get_world_share` refuse a month with `freq_code="A"` and a year
  with `"M"` before the call, naming the frequency the period implies: UN Comtrade answers
  either with no row. (https://github.com/xippios/sdk-comtrade/issues/31)
