- `get_data_preview` and `get_tariffline_data_preview` wrap UN Comtrade's public `preview` and
  `previewTariffline`: final data and tariff lines without a key, one period and one product
  code a call and at most 500 records. A second period or product code is refused before the
  call, naming the keyed task of the same data, `get_data` or `get_tariffline_data`, with its
  MCP tool, and tariff lines come as `TradeDataTarifflineRecord`, the 34 fields of upstream's
  schema. (https://github.com/xippios/sdk-comtrade/issues/23,
  https://github.com/xippios/sdk-comtrade/issues/100)
