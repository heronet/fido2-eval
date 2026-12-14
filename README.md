# FIDO2 evaluation

Zephyr firmware and Raspberry Pi host tools for evaluating an embedded FIDO2 authenticator on the Blackpill H523.

- [Scheduling and latency](docs/EXPERIMENTS.md) — memory footprint, approval latency, maintenance workflow and scheduling under different application loads.
- [Temperature monitor](experiments/retrofit/README.md) — retrofitting a BME280 temperature monitor with FIDO2 maintenance approval.

## Reproducing the figures

The recorded measurements are included in the repository. Requires Python 3.10+ and Matplotlib.

```sh
python3 tools/plot_results.py results/evaluation-20261021-135158 --out figures
python3 experiments/retrofit/analyze.py retrofit-results.tar.gz results/retrofit/stats
python3 experiments/retrofit/plot.py results/retrofit/stats figures/retrofit
```