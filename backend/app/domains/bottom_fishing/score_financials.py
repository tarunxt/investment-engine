"""Read comparable financial evidence from Screener's consolidated company page."""
from datetime import datetime

from .column_facts import sheet


def reporting_columns(table):
    """Map each (date, basis) to the original column, including empty observations."""
    columns = {}
    for values in table.values():
        for header in values:
            standalone = header.endswith("(S)")
            period = header.removesuffix("(S)").strip()
            try:
                date = datetime.strptime(period, "%b %Y")
            except ValueError:
                continue
            columns[date, "standalone" if standalone else "consolidated"] = header
    return columns


def score_financials(root):
    quarters = sheet(root, "quarters")
    columns = reporting_columns(quarters)
    if not columns:
        raise ValueError("Quarterly reporting periods unavailable")
    date = max(date for date, _ in columns)
    basis = "consolidated" if (date, "consolidated") in columns else "standalone"
    current = columns[date, basis]
    prior_date = date.replace(year=date.year - 1)
    prior = columns.get((prior_date, basis))
    facts = dict(quarter=date.strftime("%b %Y"), basis=basis)
    issues = []

    if prior is None:
        issues.append(f"{prior_date:%b %Y} comparable {basis} quarter unavailable")
    for key, values in (("sales", quarters.get("Sales") or quarters.get("Revenue", {})),
                        ("profit", quarters.get("Net Profit", {}))):
        value, previous = values.get(current), values.get(prior)
        if value is not None and previous is not None and previous > 0:
            facts[key] = 100 * (value / previous - 1)
        elif prior is not None:
            issues.append(f"{key.capitalize()} requires current and positive prior-year figures")

    def latest_column(table):
        periods = reporting_columns(table)
        if periods:
            latest = max(day for day, _ in periods)
            return latest.strftime("%b %Y"), periods.get((latest, basis))
        return None, None

    balances = sheet(root, "balance-sheet")
    period, header = latest_column(balances)
    debt, capital, reserves = (balances.get(label, {}).get(header)
                               for label in ("Borrowings", "Equity Capital", "Reserves"))
    if None not in (debt, capital, reserves) and capital + reserves > 0:
        facts.update(balance=period, leverage=debt / (capital + reserves))
    else:
        issues.append(f"Latest {basis} balance sheet lacks comparable debt or positive equity")

    ratios = sheet(root, "ratios")
    period, header = latest_column(ratios)
    roce = ratios.get("ROCE %", {}).get(header)
    if roce is not None:
        facts.update(roce_period=period, roce=roce)
    else:
        issues.append(f"Latest {basis} ROCE unavailable")
    if issues:
        facts["error"] = ". ".join(issues)
    return facts
