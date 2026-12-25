- `get_suv`, the standard unit values of `data/v1/getSUV`: a row for each product code, trade
  flow, year and quantity unit, `suv` with its range from `uv_min` to `uv_max`, as
  `SuvRecord`. It takes years, at most 12 a call, the flows `"M"` and `"X"` and one
  `qty_unit_code`, and refuses a month and every other flow before the call, since UN Comtrade
  answered a month and `RX` with no row. A product code is checked against its classification
  file, and an answer of 100,000 rows carries a note that it may be cut.
  (https://github.com/xippios/sdk-comtrade/issues/43)
