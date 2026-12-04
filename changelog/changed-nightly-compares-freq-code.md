- The nightly run of `live.yml` compares the packaged `freqCode` with UN Comtrade's
  `Frequency.json`, cut to `A` and `M` as a refresh of the lists cuts it, so a change of
  either row shows the morning after. The run sends one request more, without the key.
  (https://github.com/xippios/sdk-comtrade/issues/79)
