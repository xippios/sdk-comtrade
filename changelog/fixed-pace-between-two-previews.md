- The client sends a call to `get_data_preview` or `get_tariffline_data_preview` no sooner than
  3 s after the end of the last answer to either, where any other call waits 1.5 s. UN Comtrade
  answered a preview 3 s after an answer of `public/v1/preview` and refused one 1.5 s after it
  with HTTP 429, and `get_tariffline_data_preview` straight after `get_data_preview` then sent
  its request twice. A retry waits its own delay, as before.
  (https://github.com/xippios/sdk-comtrade/issues/138,
  https://github.com/xippios/sdk-comtrade/issues/143)
