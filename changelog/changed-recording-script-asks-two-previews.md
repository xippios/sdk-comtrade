- `scripts/record_values.py` asks UN Comtrade one preview straight after another,
  `public/v1/preview` and `public/v1/previewTariffline` in five pairs, 10 requests without the
  key, so that the client's pace between them can follow recorded answers. An HTTP 429 to a
  request without the key is kept as its answer and the run goes on, and each row of the run's
  manifest gives the seconds from the end of the answer before it to the end of its own. No task
  changes with it.
  (https://github.com/xippios/sdk-comtrade/issues/138)
