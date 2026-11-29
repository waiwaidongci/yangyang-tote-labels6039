"""Generate the deterministic synthetic observation batch."""
import numpy as np


def observation(i, rng):
    contrast = rng.uniform(23, 94)
    wrinkles = rng.uniform(0, 36)
    latency = rng.uniform(30, 1050)
    age = rng.integers(2, 310)
    relabel = contrast < 42 or (wrinkles > 22 and latency > 570)
    return {"contrast": contrast, "wrinkle_pct": wrinkles, "scan_ms": latency, "print_age": age, "relabel": int(relabel)}


def sample_rows():
    rng = np.random.default_rng(563)
    rows = []
    for i in range(180):
        measurements = observation(i, rng)
        values = {key: value.item() if isinstance(value, np.generic) else value for key, value in measurements.items()}
        rows.append({"id": f"tote-la-{i + 1:03d}", **values})
    return rows
