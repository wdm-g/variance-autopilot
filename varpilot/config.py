"""Reporting set-up: entities, departments, accounts, owners and thresholds.

Every name and number here is fictional.
"""
FISCAL_YEAR = 2026
CLOSE_MONTH = 11            # last closed month (November)
FORECAST_MONTH = 8          # forecast "8+4": actuals to August, forecast after
REPORTING_CCY = "USD"

ENTITIES = {                # entity: local currency
    "CH01": "CHF",
    "FR01": "EUR",
    "US01": "USD",
}

# Department -> (entity, function, owner name, owner email). Function drives the P&L line.
DEPARTMENTS = {
    "Lab Operations":   ("CH01", "COGS", "Anna Keller",   "anna.keller@example.com"),
    "Platform R&D":     ("CH01", "R&D",  "Marc Dubois",   "marc.dubois@example.com"),
    "Bioinformatics":   ("FR01", "R&D",  "Claire Martin", "claire.martin@example.com"),
    "Sales EMEA":       ("FR01", "S&M",  "Luca Rossi",    "luca.rossi@example.com"),
    "Sales US":         ("US01", "S&M",  "Jordan Lee",    "jordan.lee@example.com"),
    "Marketing":        ("CH01", "S&M",  "Sofia Weber",   "sofia.weber@example.com"),
    "Finance":          ("CH01", "G&A",  "Paul Meyer",    "paul.meyer@example.com"),
    "People & Facilities": ("CH01", "G&A", "Nina Rey",   "nina.rey@example.com"),
    "IT":               ("US01", "G&A",  "Sam Patel",     "sam.patel@example.com"),
}

SALES_DEPARTMENTS = ["Sales EMEA", "Sales US"]
RD_DEPARTMENTS = ["Platform R&D", "Bioinformatics"]
RD_PROJECTS = ["P-101 Assay automation", "P-102 Data pipeline", "P-103 New panel",
               "P-104 Cloud platform", "P-105 QC analytics"]

# Accounts and the expense category used by KPIs.
ACCOUNTS = {
    "Salaries": "people", "Social charges": "people", "Travel & Entertainment": "t&e",
    "Software licenses": "licenses", "Facilities & Rent": "facilities",
    "Consultants": "external", "Marketing programs": "programs",
    "Lab materials": "materials", "Depreciation": "depreciation", "Other": "other",
}

PRODUCTS = {               # product: budget price per unit in USD
    "Assay kit": 900.0, "Analysis license": 2_400.0, "Service project": 15_000.0, "Support": 600.0,
}

# A variance is "material" if both thresholds are passed.
MATERIALITY_ABS = 25_000.0   # USD
MATERIALITY_PCT = 0.10       # 10%

# R&D capitalisation (IFRS IAS 38 / Swiss GAAP FER 10). Development costs that meet the
# criteria are capitalised and amortised; under US GAAP (ASC 730) R&D is expensed as
# incurred, so set RD_CAPITALISATION = False (or run with --no-rd-capitalisation).
RD_CAPITALISATION = True
RD_CAP_ACCOUNTS = ["Salaries", "Social charges"]   # staff cost booked to development projects
RD_CAP_RATE = {                  # share of project staff cost that meets the criteria (from timesheets)
    "P-101 Assay automation": 0.40, "P-102 Data pipeline": 0.40, "P-103 New panel": 0.0,  # research phase
    "P-104 Cloud platform": 0.50, "P-105 QC analytics": 0.30,
}
RD_CAP_RATE_BUDGET = 0.30        # budget and forecast carry no project detail: one planned rate
RD_AMORTISATION_MONTHS = 36      # straight line, from the month after capitalisation
