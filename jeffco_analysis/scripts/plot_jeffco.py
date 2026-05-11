"""Plot Jeffco personnel and budget over time.

Reads data/directory.json and data/finance.json produced by fetch_jeffco.py.
Writes output/jeffco_personnel_budget.png and output/jeffco_summary.csv.

Personnel categories drawn from CCD non-fiscal "staff" file:
  - teachers_total_fte
  - lea_administrators_fte + school_administrators_fte    => administrators
  - instructional_aides_fte + instructional_coordinators_fte
    + guidance_counselors_fte + librarians_fte + librarian_media_support_fte
    + other_support_services_fte + student_support_services_fte
    => support staff (best-effort union of fields present in any year)

Budget = total current expenditures (exp_current_total).
We also pull total expenditures (exp_total) and report the breakdown by
revenue source (rev_fed_total, rev_state_total, rev_local_total).
"""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
OUT = ROOT / "output"
OUT.mkdir(parents=True, exist_ok=True)

ADMIN_FIELDS = ["lea_administrators_fte", "school_administrators_fte"]
SUPPORT_FIELDS = [
    "instructional_aides_fte",
    "instructional_coordinators_fte",
    "guidance_counselors_fte",
    "librarians_fte",
    "librarian_media_support_fte",
    "student_support_services_fte",
    "other_support_services_fte",
    "lea_administrative_support_fte",
    "school_administrative_support_fte",
]


def coerce_numeric(series: pd.Series) -> pd.Series:
    cleaned = pd.to_numeric(series, errors="coerce")
    # CCD uses sentinel negatives (-1, -2, -9) for missing / not applicable.
    return cleaned.where(cleaned >= 0)


def sum_present(df: pd.DataFrame, fields: list[str]) -> pd.Series:
    cols = [c for c in fields if c in df.columns]
    if not cols:
        return pd.Series(index=df.index, dtype=float)
    return df[cols].apply(coerce_numeric).sum(axis=1, min_count=1)


def load() -> tuple[pd.DataFrame, pd.DataFrame]:
    directory = pd.DataFrame(json.loads((DATA / "directory.json").read_text()))
    finance = pd.DataFrame(json.loads((DATA / "finance.json").read_text()))
    return directory, finance


def build_personnel(directory: pd.DataFrame) -> pd.DataFrame:
    d = directory.copy()
    d["year"] = pd.to_numeric(d["year"], errors="coerce").astype("Int64")
    d = d.sort_values("year")
    out = pd.DataFrame({"year": d["year"]})
    if "teachers_total_fte" in d.columns:
        out["teachers"] = coerce_numeric(d["teachers_total_fte"]).values
    out["administrators"] = sum_present(d, ADMIN_FIELDS).values
    out["support_staff"] = sum_present(d, SUPPORT_FIELDS).values
    if "enrollment" in d.columns:
        out["enrollment"] = coerce_numeric(d["enrollment"]).values
    return out.dropna(subset=["year"]).reset_index(drop=True)


def build_finance(finance: pd.DataFrame) -> pd.DataFrame:
    f = finance.copy()
    f["year"] = pd.to_numeric(f["year"], errors="coerce").astype("Int64")
    f = f.sort_values("year")
    out = pd.DataFrame({"year": f["year"]})
    for col in [
        "exp_total",
        "exp_current_total",
        "exp_current_instruction_total",
        "exp_current_supp_serve_total",
        "rev_total",
        "rev_fed_total",
        "rev_state_total",
        "rev_local_total",
        "rev_local_property_tax",
    ]:
        if col in f.columns:
            out[col] = coerce_numeric(f[col]).values
    return out.dropna(subset=["year"]).reset_index(drop=True)


def plot(personnel: pd.DataFrame, finance: pd.DataFrame) -> None:
    fig, ax1 = plt.subplots(figsize=(12, 7))

    color_t = "#1f77b4"
    color_s = "#2ca02c"
    color_a = "#d62728"

    ax1.plot(personnel["year"], personnel["teachers"], "-o", color=color_t,
             label="Teachers (FTE)", markersize=3)
    ax1.plot(personnel["year"], personnel["support_staff"], "-s", color=color_s,
             label="Support staff (FTE)", markersize=3)
    ax1.plot(personnel["year"], personnel["administrators"], "-^", color=color_a,
             label="Administrators (FTE)", markersize=3)

    ax1.set_xlabel("School year (fall)")
    ax1.set_ylabel("Personnel (FTE)")
    ax1.grid(True, alpha=0.3)

    ax2 = ax1.twinx()
    if "exp_current_total" in finance.columns:
        budget = finance["exp_current_total"] / 1_000  # F-33 is in thousands -> millions
        ax2.plot(finance["year"], budget, "--", color="black", linewidth=2,
                 label="Current expenditures ($M, nominal)")
    ax2.set_ylabel("Current expenditures ($ millions, nominal)")

    lines1, labels1 = ax1.get_legend_handles_labels()
    lines2, labels2 = ax2.get_legend_handles_labels()
    ax1.legend(lines1 + lines2, labels1 + labels2, loc="upper left")

    plt.title("Jefferson County R-1 (Jeffco), CO: personnel and budget over time\n"
              "Sources: NCES CCD (personnel), Census F-33 (finance)")
    fig.tight_layout()
    fig.savefig(OUT / "jeffco_personnel_budget.png", dpi=140)
    plt.close(fig)

    if {"rev_fed_total", "rev_state_total", "rev_local_total"}.issubset(finance.columns):
        fig2, ax = plt.subplots(figsize=(12, 6))
        f = finance.dropna(subset=["rev_fed_total", "rev_state_total", "rev_local_total"]).copy()
        f[["rev_fed_total", "rev_state_total", "rev_local_total"]] /= 1_000  # -> $M
        ax.stackplot(
            f["year"],
            f["rev_local_total"], f["rev_state_total"], f["rev_fed_total"],
            labels=["Local", "State", "Federal"],
            colors=["#4c78a8", "#f58518", "#54a24b"], alpha=0.85,
        )
        ax.set_xlabel("School year (fall)")
        ax.set_ylabel("Revenue ($ millions, nominal)")
        ax.set_title("Jeffco revenue by source over time (Census F-33)")
        ax.legend(loc="upper left")
        ax.grid(True, alpha=0.3)
        fig2.tight_layout()
        fig2.savefig(OUT / "jeffco_revenue_source.png", dpi=140)
        plt.close(fig2)


def summary(personnel: pd.DataFrame, finance: pd.DataFrame) -> pd.DataFrame:
    merged = pd.merge(personnel, finance, on="year", how="outer").sort_values("year")
    merged.to_csv(OUT / "jeffco_summary.csv", index=False)
    return merged


def report(summary_df: pd.DataFrame) -> None:
    df = summary_df.copy()
    df = df.set_index("year")

    def first_last(col: str) -> tuple[int, float, int, float] | None:
        s = df[col].dropna() if col in df.columns else pd.Series(dtype=float)
        if len(s) < 2:
            return None
        return int(s.index[0]), float(s.iloc[0]), int(s.index[-1]), float(s.iloc[-1])

    print("\n=== JEFFCO PERSONNEL & BUDGET OVER TIME ===\n")
    for col, label in [
        ("teachers", "Teachers (FTE)"),
        ("administrators", "Administrators (FTE)"),
        ("support_staff", "Support staff (FTE)"),
        ("enrollment", "Enrollment"),
        ("exp_current_total", "Current expenditures ($1000s)"),
        ("rev_local_total", "Local revenue ($1000s)"),
        ("rev_state_total", "State revenue ($1000s)"),
        ("rev_fed_total", "Federal revenue ($1000s)"),
    ]:
        r = first_last(col)
        if r is None:
            continue
        y0, v0, y1, v1 = r
        pct = (v1 / v0 - 1) * 100 if v0 else float("nan")
        print(f"  {label:34s} {y0}: {v0:>14,.0f}   {y1}: {v1:>14,.0f}   {pct:+.0f}%")

    if {"rev_fed_total", "rev_state_total", "rev_local_total"}.issubset(df.columns):
        last = df.dropna(subset=["rev_fed_total", "rev_state_total", "rev_local_total"]).iloc[-1]
        total = last["rev_fed_total"] + last["rev_state_total"] + last["rev_local_total"]
        print(f"\n  Most recent revenue mix ({int(last.name)}):")
        print(f"    Local:   {last['rev_local_total']/total*100:5.1f}%")
        print(f"    State:   {last['rev_state_total']/total*100:5.1f}%")
        print(f"    Federal: {last['rev_fed_total']/total*100:5.1f}%")


def main() -> int:
    directory, finance_raw = load()
    print(f"Loaded {len(directory)} directory rows, {len(finance_raw)} finance rows")
    print("Directory columns:", sorted(directory.columns.tolist()))
    print("Finance columns:", sorted(finance_raw.columns.tolist()))

    personnel = build_personnel(directory)
    finance = build_finance(finance_raw)
    plot(personnel, finance)
    merged = summary(personnel, finance)
    report(merged)
    print(f"\nWrote: {OUT/'jeffco_personnel_budget.png'}")
    print(f"Wrote: {OUT/'jeffco_revenue_source.png'}")
    print(f"Wrote: {OUT/'jeffco_summary.csv'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
