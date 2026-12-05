- `DataAvailability`, `DataAvailabilityTariffline`, `MetadataNote` and `WorldShare` keep each
  time as UN Comtrade prints it beside its reading, `first_released_text` beside
  `first_released` and so on: upstream prints seven fractional digits, of which the
  `datetime` keeps six. `comtrade_get_world_share`'s cap rises from 100 KB to 150 KB, so that
  one period for every reporter still reaches an agent whole. (sdk-core ADR-0060,
  https://github.com/xippios/sdk-comtrade/issues/99)
