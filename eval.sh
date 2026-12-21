# model-id=20261127_024449: HGT+GRU
# model-id=20261128_001009: GRU
# model-id=20261128_115026: HGT

uv run python -m model.eval --model-id 20261127_024449            --k 20
uv run python -m model.eval --model-id 20261128_001009 --only-gru --k 20
uv run python -m model.eval --model-id 20261128_115026 --only-hgt --k 20

uv run python -m model.helper_eval.outputIndicator --gru-hgt-id 20261127_024449 --hgt-id 20261128_115026 --gru-id 20261128_001009 --return-summary-path ./csv/return_summary_k20.csv --k 20
