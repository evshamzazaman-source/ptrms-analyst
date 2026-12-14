import datetime as dt
import io

import numpy as np
import pandas as pd
import pytest

DAYS = [dt.date(2024, 12, 4), dt.date(2024, 12, 11)]
IONS = ["m33.033 (m33_Peak1) (Conc)", "m59.049 (m59_Peak0) (Conc)", "m79.054 (m79_Peak0) (Conc)"]


def excel_days(ts):
    return (pd.Timestamp(ts) - pd.Timestamp("1899-12-30")) / pd.Timedelta(days=1)


@pytest.fixture
def export_bytes():
    """Ionicon-style tab-separated export: 2 days, 2 s cycles from 09:00 to 10:00."""
    rng = np.random.default_rng(0)
    rows = []
    for d_i, day in enumerate(DAYS):
        t0 = pd.Timestamp.combine(day, dt.time(9, 0))
        for k in range(1800):
            t = t0 + pd.Timedelta(seconds=2 * k)
            phase2 = t >= t0 + pd.Timedelta(minutes=30)
            rows.append(
                [excel_days(t), 2.0 * k, k + 1, k + 1, "file.h5"]
                + [10 + 5 * phase2 + d_i + rng.normal(0, 0.5), 20 + rng.normal(0, 0.5), 5 - 2 * phase2 + rng.normal(0, 0.2)]
            )
    df = pd.DataFrame(rows, columns=["AbsTime", "RelTime", "Cycle", "CycleInFile", "Filename"] + IONS)
    return df.to_csv(sep="\t", index=False).encode()


@pytest.fixture
def peaklist_bytes():
    df = pd.DataFrame(
        {
            "m/z": [33.033, 59.050, 79.058],
            "MW": [32.033, 58.05, 78.05],
            " Ion formula ": ["CH4O-H+", "C3H6O-H+", "C6H6-H+"],
            "Possible compound(s)": ["Methanol", "Acetone", "Benzene"],
            "Group": ["CxHyO", "CxHyO", "Aromatics"],
            "kRate, 120 Td": [2.2, 3.0, 1.9],
        }
    )
    buf = io.BytesIO()
    df.to_excel(buf, index=False)
    return buf.getvalue()


@pytest.fixture
def logsheet_bytes():
    df = pd.DataFrame(
        {
            "Date": pd.to_datetime(DAYS),
            "Condition": ["Reference", "Catalyst "],
            "B1_start": [dt.time(9, 0), dt.time(9, 0)],
            "B1_end": [dt.time(9, 29), dt.time(9, 29)],
            "B2_start": [dt.time(9, 31), dt.time(9, 31)],
            "B2_end": [dt.time(9, 59), dt.time(9, 59)],
            "Notes": ["", "Outlier"],
        }
    )
    buf = io.BytesIO()
    df.to_excel(buf, index=False)
    return buf.getvalue()
