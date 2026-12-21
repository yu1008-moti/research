# model-id=20261127_024449: HGT+GRU
# model-id=20261128_001009: GRU
# model-id=20261128_115026: HGT

uv run python -m model.eval --model-id 20261127_024449
uv run python -m model.eval --model-id 20261128_001009 --only-gru
uv run python -m model.eval --model-id 20261128_115026 --only-hgt