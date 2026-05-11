# Jeffco (Jefferson County, CO R-1) personnel + budget analysis

Scripts to download Jeffco's historical personnel and finance data, plot
administrators / teachers / support staff against the budget over time, and
summarize where the spending money comes from.

## Data sources

The longest continuous histories for a US school district come from federal
re-publications of district records:

- **Personnel (NCES Common Core of Data, "district directory" + "staff" files)**
  — annual FTE counts for teachers and (in most years) administrators,
  instructional aides, counselors, librarians, and other support staff.
  Coverage: school years 1986–87 through ~2022–23.
- **Finance (US Census Annual Survey of School System Finances, F-33)** — annual
  revenue (by source: local / state / federal) and expenditures (current
  spending, instruction, support services, capital, debt service) for every
  US school district. Coverage: ~1991–92 through ~2021–22.

Both are exposed through the **Urban Institute Education Data API** at
`educationdata.urban.org`, which keeps a uniform JSON schema across decades.
Jeffco's NCES LEAID is `0802340`.

## Layout

```
scripts/
  fetch_jeffco.py   # downloads directory + finance JSON for every available year
  plot_jeffco.py    # builds the personnel-vs-budget plot + a revenue-source plot
data/               # populated by fetch_jeffco.py (directory.json, finance.json)
output/             # populated by plot_jeffco.py (PNG + CSV summary)
```

## How to run

```sh
python3 -m pip install pandas matplotlib
python3 scripts/fetch_jeffco.py   # ~2–5 min, ~70 round-trips to the API
python3 scripts/plot_jeffco.py
```

The fetch script is idempotent; rerun it if you want a year added later.

## Network requirement

`fetch_jeffco.py` needs outbound HTTPS to `educationdata.urban.org`. This
sandboxed environment denies that host (`x-deny-reason: host_not_allowed`),
so the data fetch and the plot were not run here — only the scripts were
prepared. Run the two commands above in an environment with normal egress
and the plot will populate.

## Personnel categories

The script aggregates CCD non-fiscal staff fields (whichever are populated
in a given year) into three lines:

- **Teachers**: `teachers_total_fte`
- **Administrators**: `lea_administrators_fte + school_administrators_fte`
- **Support staff**: `instructional_aides_fte + instructional_coordinators_fte
  + guidance_counselors_fte + librarians_fte + librarian_media_support_fte
  + student_support_services_fte + other_support_services_fte
  + lea_administrative_support_fte + school_administrative_support_fte`

Sentinel negatives (`-1`, `-2`, `-9` = "not reported") are dropped before
summing.

## Budget series

The plot's right axis is `exp_current_total` (total current expenditures,
F-33). The companion plot stacks `rev_local_total / rev_state_total /
rev_fed_total` to show where the money comes from.

All dollars are **nominal** (not inflation-adjusted). To convert to constant
dollars, multiply by a CPI-U deflator before plotting.
