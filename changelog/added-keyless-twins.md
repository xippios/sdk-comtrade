- `get_metadata_preview`, `get_data_availability_preview` and
  `get_tariffline_availability_preview` wrap UN Comtrade's public `getMetadata`, `getDA` and
  `getDATariffline` without a key, taking `reporter_code` and `period`, which upstream honours
  there though its spec lists neither. The tariff-line datasets come as
  `DataAvailabilityTariffline`, with `total_records` and `length_cmd_code`.
  (https://github.com/xippios/sdk-comtrade/issues/25)
