"""Time the data pipeline on a fixed synthetic workload.

Run: python scripts/bench_data.py
Numbers depend on the machine; report them together with the hardware they came from.
Uses the system clock (time.perf_counter), which is fine here: this is a benchmark,
not part of the pipeline.
"""

import statistics
import tempfile
import time
from pathlib import Path

from speedbump.data.partition import chronological_split
from speedbump.data.storage import load_dataset, save_dataset
from speedbump.data.synthetic import generate_synthetic

BARS = 10_000  # about 40 years of trading days
RUNS = 7


def main() -> None:
    start = time.perf_counter()
    dataset = generate_synthetic(seed=1, days=BARS)
    generate_s = time.perf_counter() - start

    with tempfile.TemporaryDirectory() as folder:
        path = save_dataset(dataset, Path(folder))
        loads = []
        for _ in range(RUNS):
            start = time.perf_counter()
            load_dataset(path)  # parse + validate every row + verify checksum
            loads.append(time.perf_counter() - start)
        size = path.stat().st_size

    start = time.perf_counter()
    chronological_split(dataset)
    split_s = time.perf_counter() - start

    median = statistics.median(loads)
    print(f"workload: {BARS:,} synthetic bars, CSV size {size:,} bytes")
    print(f"generate:             {generate_s * 1000:8.1f} ms")
    print(f"load+validate+verify: {median * 1000:8.1f} ms median of {RUNS} "
          f"(min {min(loads) * 1000:.1f}, max {max(loads) * 1000:.1f}) "
          f"= {BARS / median:,.0f} bars/s")
    print(f"chronological split:  {split_s * 1e6:8.1f} us")


if __name__ == "__main__":
    main()
