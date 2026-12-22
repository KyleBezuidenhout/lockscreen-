"""Getting customers in (CSV import, public join page) and their pass links back out."""
import csv
import io
import re
import secrets
from dataclasses import dataclass, field

import segno
from email_validator import EmailNotValidError, validate_email
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from ..models import Member, Store, new_serial, utcnow

MAX_CSV_BYTES = 2 * 1024 * 1024
MAX_CSV_ROWS = 5000
COLUMNS = {
    "email": {"email", "emailaddress", "mail"},
    "first_name": {"firstname", "first", "givenname", "forename"},
    "last_name": {"lastname", "last", "surname", "familyname"},
    "name": {"name", "fullname", "customername", "customer", "contactname"},
    "external_customer_id": {"customerid", "externalid", "externalcustomerid", "contactid", "recordid"},
}


def new_join_code(name: str) -> str:
    """Printed on posters, so it is readable, unique and never changes."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40].strip("-")
    return f"{slug or 'join'}-{secrets.token_hex(3)}"


def clean(text: str | None) -> str:
    """One line, no control characters (Postgres rejects NUL outright)."""
    return "".join(c for c in " ".join((text or "").split()) if c.isprintable())


def clean_email(text: str | None) -> str | None:
    try:
        email = validate_email(clean(text), check_deliverability=False).normalized.lower()
    except EmailNotValidError:
        return None
    return email if len(email) <= 320 else None


def qr(url: str, kind: str = "svg") -> bytes:
    """A standalone image. segno's svg_inline leaves out the namespace, which <img> needs."""
    out = io.BytesIO()
    segno.make(url, error="m").save(out, kind=kind, scale=6 if kind == "svg" else 24, border=2 if kind == "svg" else 4)
    return out.getvalue()


# ---------------------------------------------------------------- CSV in
@dataclass
class Parsed:
    rows: list[dict] = field(default_factory=list)      # valid, one per email
    problems: list[dict] = field(default_factory=list)  # {"line", "reason"}
    repeated: int = 0
    ignored_columns: list[str] = field(default_factory=list)


def _decode(data: bytes) -> str:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        encodings = ("utf-16",)
    else:
        encodings = ("utf-8-sig", "cp1252")  # cp1252: what Excel on Windows saves by default
    for e in encodings:
        try:
            return data.decode(e)
        except UnicodeDecodeError:
            continue
    raise ValueError("That file could not be read as text. Save it as CSV and try again.")


def _field_for(header: str) -> str | None:
    key = re.sub(r"[^a-z0-9]", "", header.lower())
    return next((f for f, names in COLUMNS.items() if key in names), None)


def parse_csv(data: bytes) -> Parsed:
    """Raises ValueError with a message for the person when the file as a whole is unusable."""
    if len(data) > MAX_CSV_BYTES:
        raise ValueError("That file is over 2 MB. Split it into smaller files.")
    if data[:4] == b"PK\x03\x04" or data[:4] == b"\xd0\xcf\x11\xe0":
        raise ValueError("That is an Excel file. In Excel, choose Save As and pick CSV.")
    text = _decode(data)
    first = next((line for line in text.splitlines() if line.strip()), "")
    if not first:
        raise ValueError("That file is empty.")
    delimiter = max(",;\t|", key=first.count)
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    out, seen, index = Parsed(), set(), None
    try:
        for cells in reader:
            if not any(c.strip() for c in cells):
                continue
            if index is None:
                index = {}
                for i, header in enumerate(cells):
                    f = _field_for(header)
                    if f and f not in index:
                        index[f] = i
                    elif header.strip():
                        out.ignored_columns.append(clean(header)[:60])
                if "email" not in index:
                    raise ValueError("No email column found. The first row must name the columns, including one called email.")
                continue
            if len(out.rows) + len(out.problems) + out.repeated >= MAX_CSV_ROWS:
                raise ValueError(f"That file has more than {MAX_CSV_ROWS:,} customers. Split it into smaller files.")
            row = {f: clean(cells[i]) if i < len(cells) else "" for f, i in index.items()}
            email = clean_email(row["email"])
            if email is None:
                shown = row["email"][:60]
                out.problems.append({"line": reader.line_num,
                                     "reason": f"{shown} is not a valid email" if shown else "No email"})
                continue
            if email in seen:
                out.repeated += 1
                continue
            seen.add(email)
            first_name, last_name = row.get("first_name", ""), row.get("last_name", "")
            if not first_name and not last_name and row.get("name"):
                first_name, _, last_name = row["name"].partition(" ")
            out.rows.append({"email": email, "first_name": first_name[:100], "last_name": last_name[:100],
                             "external_customer_id": row.get("external_customer_id", "")[:100] or None})
    except csv.Error as exc:
        raise ValueError(f"Line {reader.line_num} could not be read as CSV: {exc}")
    if not out.rows and not out.problems:
        raise ValueError("That file has column names but no customers.")
    return out


def existing_emails(db: Session, store_id: int, emails: list[str]) -> set[str]:
    return set(db.scalars(select(Member.email).where(Member.store_id == store_id, Member.email.in_(emails))))


def add_imported(db: Session, store_id: int, rows: list[dict]) -> int:
    """All or nothing. Existing customers are left exactly as they are, so re-running a file is safe."""
    now = utcnow()
    values = [r | {"store_id": store_id, "serial_number": new_serial(), "points_balance": 0, "lifetime_points": 0,
                   "created_at": now, "source": "import", "consented_at": now} for r in rows]
    added = db.scalars(insert(Member).values(values).on_conflict_do_nothing(
        index_elements=["store_id", "email"]).returning(Member.id)).all() if values else []
    db.commit()
    return len(added)


# ---------------------------------------------------------------- CSV out
def _cell(v: str) -> str:
    """Names come from the public. A leading = + - @ would run as a formula when opened in Excel."""
    return f"'{v}" if v[:1] in ("=", "+", "-", "@") else v


def links_csv(db: Session, store: Store, base: str, saved: set[int]) -> str:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["email", "first_name", "last_name", "customer_id", "pass_link", "saved_on_phone"])
    for m in db.scalars(select(Member).where(Member.store_id == store.id).order_by(Member.id)):
        w.writerow([_cell(m.email or ""), _cell(m.first_name), _cell(m.last_name), _cell(m.external_customer_id or ""),
                    f"{base}/join/{m.serial_number}", "yes" if m.id in saved else "no"])
    return "\ufeff" + out.getvalue()  # the mark makes Excel read accents correctly
