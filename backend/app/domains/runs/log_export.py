"""Sanitized export uses the same bounded projection as stored/read events."""
from app.domains.runs.log_safety import safe_details


def safe_export_details(value, depth=0):
    return safe_details(value)
