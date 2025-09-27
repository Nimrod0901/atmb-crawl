import csv
from pathlib import Path

from .models import Record, Rdi, YesOrNo


# All comments are in English per user's preference.


def load_existing_records(csv_path: str | Path) -> tuple[list[Record], set[str]]:
    """Load existing records from CSV and return (records, address_keys)."""
    csv_path = Path(csv_path)
    if not csv_path.exists():
        return [], set()

    records = []
    address_keys = set()

    try:
        with csv_path.open("r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                try:
                    # Parse the record from CSV
                    record = Record(
                        name=row["name"],
                        street=row["street"],
                        city=row["city"],
                        state=row["state"],
                        zip=row["zip"],
                        price=row["price"],
                        link=row["link"],
                        rdi=Rdi(row["rdi"]),
                        cmra=YesOrNo(row["CMRA"]),
                        is_retry_result=row.get("is_retry_result", "False").lower()
                        == "true",
                    )
                    records.append(record)

                    # Create address key for deduplication
                    address_key = (
                        f"{row['street']}|{row['city']}|{row['state']}|{row['zip']}"
                    )
                    address_keys.add(address_key)

                except (KeyError, ValueError):
                    # Skip malformed rows
                    continue

    except Exception:
        # If file is corrupted or unreadable, return empty results
        return [], set()

    return records, address_keys


def save_records(records: list[Record], save_path: str | Path) -> None:
    """Write records to CSV sorted by priority: Residential + Non-CMRA first."""
    save_path = Path(save_path)
    save_path.parent.mkdir(parents=True, exist_ok=True)

    # Sort by priority: Residential + Non-CMRA first
    def sort_key(r: Record) -> tuple[int, str, str]:
        # Priority 0: Residential + Non-CMRA (best)
        # Priority 1: Residential + CMRA
        # Priority 2: Commercial + Non-CMRA
        # Priority 3: Commercial + CMRA (worst)
        # Priority 4: Unknown RDI

        if r.rdi == Rdi.Residential and r.cmra == YesOrNo.N:
            priority = 0
        elif r.rdi == Rdi.Residential and r.cmra == YesOrNo.Y:
            priority = 1
        elif r.rdi == Rdi.Commercial and r.cmra == YesOrNo.N:
            priority = 2
        elif r.rdi == Rdi.Commercial and r.cmra == YesOrNo.Y:
            priority = 3
        else:  # Unknown RDI
            priority = 4

        return (priority, r.state, r.city)

    records_sorted = sorted(records, key=sort_key)

    with save_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(
            ["name", "street", "city", "state", "zip", "price", "link", "rdi", "CMRA"]
        )
        for r in records_sorted:
            w.writerow(
                [
                    r.name,
                    r.street,
                    r.city,
                    r.state,
                    r.zip,
                    r.price,
                    r.link,
                    r.rdi.value,
                    r.cmra.value,
                ]
            )
