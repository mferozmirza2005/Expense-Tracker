REQUIRED_VALUE_COLUMNS = frozenset({"amount", "currency", "spent_on"})
CATEGORY_COLUMNS = frozenset({"category_id", "category_name"})
OPTIONAL_COLUMNS = frozenset({"description"})
ALLOWED_COLUMNS = REQUIRED_VALUE_COLUMNS | CATEGORY_COLUMNS | OPTIONAL_COLUMNS


def normalize_headers(headers: list[str] | None) -> list[str]:
    """Validate a CSV header row and return normalized column names."""
    if not headers or not any(header and header.strip() for header in headers):
        raise ValueError("The CSV header row is missing.")

    normalized = [
        header.strip().lower() if header else ""
        for header in headers
    ]

    if any(not header for header in normalized):
        raise ValueError("The CSV contains an empty column name.")

    if len(normalized) != len(set(normalized)):
        raise ValueError("The CSV contains duplicate column names.")

    present = set(normalized)
    missing = set(REQUIRED_VALUE_COLUMNS - present)

    if not (CATEGORY_COLUMNS & present):
        missing.add("category_id or category_name")

    unexpected = present - ALLOWED_COLUMNS

    if missing:
        raise ValueError(
            "Missing required CSV columns: " + ", ".join(sorted(missing))
        )

    if unexpected:
        raise ValueError(
            "Unexpected CSV columns: " + ", ".join(sorted(unexpected))
        )

    return normalized


def is_blank_row(row: dict[str | None, str | None]) -> bool:
    return not any(
        value and value.strip()
        for value in row.values()
        if isinstance(value, str)
    )


def parse_data_row(
    row: dict[str | None, str | None],
    headers: list[str],
) -> dict[str, str]:
    """Return stripped values for a data row, or raise ValueError."""
    if None in row:
        raise ValueError("The row contains more values than the header.")

    if any(row.get(header) is None for header in headers):
        raise ValueError("The row contains fewer values than the header.")

    values = {
        header: (row.get(header) or "").strip()
        for header in headers
    }

    if not values.get("category_id") and not values.get("category_name"):
        raise ValueError("A category id or category name is required.")

    return values
