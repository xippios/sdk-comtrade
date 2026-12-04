- `count_data` and `get_data` take `mos_code`, upstream's `mosCode`, a service's mode of
  supply: `"0"` to `"4"`, the values a recording shows filtering. Any other value is refused
  before the call, `"Mode 1"` to `"Mode 4"` of `list_codes("mosCode")` among them, which
  upstream answers with HTTP 400. (https://github.com/xippios/sdk-comtrade/issues/26)
