- `scripts/refresh_reference.py` compares each value that it writes with the row UN Comtrade
  served and stops, before a write, where a row model changed one, a padded text stripped or
  a date cut say. The nightly run of `live.yml` fetches through the same code, so such a row
  fails it, named by its position and its keys and never by a value, since that log is
  public. The four flags that `TradeDataItems.json` serves as the texts `"True"` and
  `"False"` stay booleans in the packaged table.
  (https://github.com/xippios/sdk-comtrade/issues/41)
