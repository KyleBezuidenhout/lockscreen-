"""CLI for per-client Apple provisioning.

    python -m app.provision check
    python -m app.provision list
    python -m app.provision new  acme --name "Acme Deal Status"
    python -m app.provision rotate acme --resource-id <asc_resource_id>
    python -m app.provision expiring --days 30

Every call hits production App Store Connect. `new` creates a permanent, globally unique
Pass Type ID - think before you run it.
"""
import argparse
import datetime as dt
import sys

from .config import get_settings
from .services.asc import AppStoreConnectClient, AscError, AscNotConfigured, write_to_vault


def _client() -> AppStoreConnectClient:
    try:
        return AppStoreConnectClient()
    except AscNotConfigured as exc:
        sys.exit(f"not configured: {exc}")


def cmd_check(_args) -> int:
    c = _client()
    r = c.list_pass_type_ids(limit=1)
    if not r.ok:
        print(f"FAIL {r.status}: {r.error}")
        return 1
    print(f"OK - key {c.s.asc_key_id} on issuer {c.s.asc_issuer_id} can read passTypeIds")
    return 0


def cmd_list(_args) -> int:
    c = _client()
    r = c.list_pass_type_ids()
    if not r.ok:
        print(f"FAIL {r.status}: {r.error}")
        return 1
    rows = r.data.get("data", [])
    if not rows:
        print("no pass type ids yet")
        return 0
    for row in rows:
        a = row.get("attributes", {})
        print(f"{row['id']}  {a.get('identifier', ''):<42} {a.get('name', '')}")
    return 0


def cmd_new(args) -> int:
    c = _client()
    try:
        material = c.provision_client(args.slug, args.name or args.slug, with_nfc=args.nfc)
    except AscError as exc:
        if exc.result.conflict:
            print(f"conflict: {c.pass_type_identifier(args.slug)} is already taken "
                  f"(globally, not just on this team) - choose another slug")
            return 2
        print(exc)
        return 1
    target = write_to_vault(material, get_settings().vault_dir)
    print(f"created {material.pass_type_identifier}")
    print(f"  asc_resource_id  {material.asc_resource_id}")
    print(f"  certificate_id   {material.certificate_id}")
    print(f"  expires          {material.expiration_date}")
    print(f"  vault            {target}")
    return 0


def cmd_rotate(args) -> int:
    """Re-issue the certificate for an existing identifier. Installed passes keep working:
    they are bound to the identifier, not to the certificate."""
    c = _client()
    try:
        material = c.provision_client(args.slug, args.slug, with_nfc=args.nfc,
                                      reuse_resource_id=args.resource_id)
    except AscError as exc:
        print(exc)
        return 1
    target = write_to_vault(material, get_settings().vault_dir)
    print(f"rotated {material.pass_type_identifier} -> expires {material.expiration_date}")
    print(f"  vault {target}")
    print("  deploy the new .p12 before the old certificate expires, then revoke the old one")
    return 0


def cmd_expiring(args) -> int:
    """Pass certificates last a year; expiry breaks signing AND pushes for that client."""
    c = _client()
    listed = c.list_pass_type_ids()
    if not listed.ok:
        print(f"FAIL {listed.status}: {listed.error}")
        return 1
    cutoff = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=args.days)
    found = 0
    for row in listed.data.get("data", []):
        certs = c.certificates_for_pass_type_id(row["id"])
        if not certs.ok:
            continue
        for cert in certs.data.get("data", []):
            raw = cert.get("attributes", {}).get("expirationDate")
            if not raw:
                continue
            when = dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if when <= cutoff:
                found += 1
                print(f"{row['attributes'].get('identifier')}  expires {raw}  "
                      f"resource_id={row['id']} cert={cert['id']}")
    if not found:
        print(f"nothing expiring within {args.days} days")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m app.provision", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("check", help="verify the API key works").set_defaults(fn=cmd_check)
    sub.add_parser("list", help="list pass type ids on the team").set_defaults(fn=cmd_list)

    new = sub.add_parser("new", help="create a Pass Type ID + certificate for a client")
    new.add_argument("slug", help="client slug, e.g. acme -> pass.com.meetautom8.acme")
    new.add_argument("--name", help="human label shown in the Apple account")
    new.add_argument("--nfc", action="store_true", help="PASS_TYPE_ID_WITH_NFC (needs Apple approval)")
    new.set_defaults(fn=cmd_new)

    rot = sub.add_parser("rotate", help="re-issue a certificate for an existing identifier")
    rot.add_argument("slug")
    rot.add_argument("--resource-id", required=True, help="asc_resource_id from manifest.json")
    rot.add_argument("--nfc", action="store_true")
    rot.set_defaults(fn=cmd_rotate)

    exp = sub.add_parser("expiring", help="certificates expiring soon")
    exp.add_argument("--days", type=int, default=30)
    exp.set_defaults(fn=cmd_expiring)

    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
