#!/usr/bin/env python3
"""
VC Lead Intake Workflow Tool

Automates the process of receiving a new company/founder lead:
1. Check if already in Affinity CRM
2. Create new organization + person entry in the "Deals" list
3. Set status to "outbound"
4. Create a 2-week "answer?" reminder
5. Open LinkedIn profile & draft a personalized outreach message
"""

import argparse
import json
import os
import sys
import webbrowser
from datetime import datetime, timedelta
from textwrap import dedent

import requests
from dotenv import load_dotenv

load_dotenv()

# ─── Configuration ──────────────────────────────────────────────────────────

AFFINITY_API_KEY = os.getenv("AFFINITY_API_KEY", "")
AFFINITY_BASE_URL = "https://api.affinity.co"
DEALS_LIST_NAME = os.getenv("AFFINITY_DEALS_LIST_NAME", "Deals")
YOUR_NAME = os.getenv("YOUR_NAME", "")  # Used in outreach message drafting

# ─── Affinity API Client ────────────────────────────────────────────────────


class AffinityClient:
    """Thin wrapper around the Affinity CRM v1 API."""

    def __init__(self, api_key: str):
        if not api_key:
            print("ERROR: AFFINITY_API_KEY is not set.")
            print("Set it in your .env file or as an environment variable.")
            sys.exit(1)
        self.session = requests.Session()
        self.session.auth = ("", api_key)
        self.session.headers.update({"Content-Type": "application/json"})
        self.base = AFFINITY_BASE_URL

    def _get(self, path: str, params: dict | None = None) -> dict | list:
        r = self.session.get(f"{self.base}{path}", params=params)
        r.raise_for_status()
        return r.json()

    def _post(self, path: str, data: dict) -> dict:
        r = self.session.post(f"{self.base}{path}", json=data)
        r.raise_for_status()
        return r.json()

    # ── Organizations ──

    def search_organizations(self, term: str) -> list[dict]:
        """Search organizations by name or domain."""
        return self._get("/organizations", params={"term": term})

    def create_organization(self, name: str, domain: str | None = None) -> dict:
        data = {"name": name}
        if domain:
            data["domain"] = domain
        return self._post("/organizations", data)

    # ── Persons ──

    def search_persons(self, term: str) -> list[dict]:
        """Search persons by name or email."""
        result = self._get("/persons", params={"term": term})
        # The API returns {"persons": [...]} or a list directly
        if isinstance(result, dict) and "persons" in result:
            return result["persons"]
        return result if isinstance(result, list) else []

    def create_person(
        self,
        first_name: str,
        last_name: str,
        emails: list[str] | None = None,
        organization_ids: list[int] | None = None,
    ) -> dict:
        data = {"first_name": first_name, "last_name": last_name}
        if emails:
            data["emails"] = emails
        if organization_ids:
            data["organization_ids"] = organization_ids
        return self._post("/persons", data)

    # ── Lists ──

    def get_lists(self) -> list[dict]:
        return self._get("/lists")

    def find_list_by_name(self, name: str) -> dict | None:
        lists = self.get_lists()
        for lst in lists:
            if lst.get("name", "").lower() == name.lower():
                return lst
        return None

    def get_list(self, list_id: int) -> dict:
        return self._get(f"/lists/{list_id}")

    # ── List Entries ──

    def get_list_entries(self, list_id: int) -> list[dict]:
        return self._get(f"/lists/{list_id}/list-entries")

    def create_list_entry(self, list_id: int, entity_id: int) -> dict:
        return self._post(
            f"/lists/{list_id}/list-entries", {"entity_id": entity_id}
        )

    # ── Fields & Field Values ──

    def get_fields(self, list_id: int | None = None) -> list[dict]:
        """Get field definitions. If list_id provided, scoped to that list."""
        params = {}
        if list_id is not None:
            params["list_id"] = list_id
        # Try list-specific fields endpoint
        result = self._get(f"/lists/{list_id}/fields") if list_id else self._get("/fields", params)
        if isinstance(result, dict) and "fields" in result:
            return result["fields"]
        return result if isinstance(result, list) else []

    def get_field_values(
        self,
        organization_id: int | None = None,
        person_id: int | None = None,
        list_entry_id: int | None = None,
    ) -> list[dict]:
        params = {}
        if organization_id:
            params["organization_id"] = organization_id
        if person_id:
            params["person_id"] = person_id
        if list_entry_id:
            params["list_entry_id"] = list_entry_id
        return self._get("/field-values", params=params)

    def create_field_value(self, field_id: int, entity_id: int, value) -> dict:
        return self._post(
            "/field-values",
            {"field_id": field_id, "entity_id": entity_id, "value": value},
        )

    # ── Notes ──

    def create_note(
        self,
        content: str,
        person_ids: list[int] | None = None,
        organization_ids: list[int] | None = None,
    ) -> dict:
        data = {"content": content}
        if person_ids:
            data["person_ids"] = person_ids
        if organization_ids:
            data["organization_ids"] = organization_ids
        return self._post("/notes", data)

    # ── Auth ──

    def whoami(self) -> dict:
        """Get current authenticated user info (for owner_id)."""
        return self._get("/auth/whoami")

    # ── Reminders ──

    def create_reminder(
        self,
        person_id: int | None = None,
        organization_id: int | None = None,
        content: str = "answer?",
        remind_at: str | None = None,
    ) -> dict | None:
        """
        Try to create a reminder via the v1 API.
        Falls back to creating a note if the endpoint is unavailable.
        """
        if remind_at is None:
            remind_at = (datetime.now() + timedelta(weeks=2)).isoformat()

        # Get current user as reminder owner
        try:
            me = self.whoami()
            owner_id = me.get("id")
        except requests.HTTPError:
            owner_id = None

        data = {"content": content, "remind_at": remind_at, "type": 0}
        if owner_id:
            data["owner_id"] = owner_id
        if person_id:
            data["person_id"] = person_id
        if organization_id:
            data["organization_id"] = organization_id

        try:
            return self._post("/reminders", data)
        except requests.HTTPError as e:
            if e.response is not None and e.response.status_code in (404, 405):
                print(
                    "  [INFO] Reminders API endpoint not available. "
                    "Creating a note instead."
                )
                reminder_date = (datetime.now() + timedelta(weeks=2)).strftime(
                    "%Y-%m-%d"
                )
                note_content = (
                    f"REMINDER ({reminder_date}): {content}\n\n"
                    f"Follow up on this lead by {reminder_date}."
                )
                person_ids = [person_id] if person_id else None
                org_ids = [organization_id] if organization_id else None
                return self.create_note(
                    note_content,
                    person_ids=person_ids,
                    organization_ids=org_ids,
                )
            raise


# ─── Workflow Logic ─────────────────────────────────────────────────────────


def extract_domain_from_url(url: str) -> str | None:
    """Extract domain from a company URL."""
    url = url.strip().lower()
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    from urllib.parse import urlparse

    parsed = urlparse(url)
    domain = parsed.netloc or parsed.path
    domain = domain.replace("www.", "")
    return domain if domain else None


def extract_linkedin_name(linkedin_url: str) -> tuple[str, str] | None:
    """Try to extract a name from a LinkedIn URL slug (best-effort)."""
    from urllib.parse import urlparse

    parsed = urlparse(linkedin_url)
    path = parsed.path.strip("/")
    # e.g., "in/john-doe-123abc"
    if path.startswith("in/"):
        slug = path[3:].split("/")[0]
        # Remove trailing ID numbers
        parts = slug.split("-")
        name_parts = []
        for p in parts:
            if p.isdigit() or (len(p) > 5 and any(c.isdigit() for c in p)):
                break
            name_parts.append(p.capitalize())
        if len(name_parts) >= 2:
            return name_parts[0], " ".join(name_parts[1:])
        elif len(name_parts) == 1:
            return name_parts[0], ""
    return None


def check_existing_in_crm(
    client: AffinityClient,
    company_name: str | None,
    company_url: str | None,
    founder_name: str | None,
) -> tuple[dict | None, dict | None]:
    """
    Check if company or founder already exists in Affinity.
    Returns (organization, person) if found.
    """
    found_org = None
    found_person = None

    # Search by company name
    if company_name:
        print(f"  Searching for organization: '{company_name}'...")
        orgs = client.search_organizations(company_name)
        if isinstance(orgs, dict) and "organizations" in orgs:
            orgs = orgs["organizations"]
        for org in (orgs if isinstance(orgs, list) else []):
            if org.get("name", "").lower() == company_name.lower():
                found_org = org
                print(f"  FOUND: {org['name']} (ID: {org['id']})")
                break

    # Search by domain
    if not found_org and company_url:
        domain = extract_domain_from_url(company_url)
        if domain:
            print(f"  Searching by domain: '{domain}'...")
            orgs = client.search_organizations(domain)
            if isinstance(orgs, dict) and "organizations" in orgs:
                orgs = orgs["organizations"]
            for org in (orgs if isinstance(orgs, list) else []):
                org_domain = org.get("domain", "") or ""
                if domain in org_domain.lower():
                    found_org = org
                    print(f"  FOUND: {org['name']} (ID: {org['id']})")
                    break

    # Search by founder name
    if founder_name:
        print(f"  Searching for person: '{founder_name}'...")
        persons = client.search_persons(founder_name)
        for person in persons:
            full_name = f"{person.get('first_name', '')} {person.get('last_name', '')}".strip()
            if full_name.lower() == founder_name.lower():
                found_person = person
                print(f"  FOUND: {full_name} (ID: {person['id']})")
                break

    return found_org, found_person


def discover_list_fields(client: AffinityClient, list_id: int) -> list[dict]:
    """Auto-discover custom fields on a list and display them."""
    print(f"\n  Discovering custom fields on list (ID: {list_id})...")
    try:
        fields = client.get_fields(list_id=list_id)
    except requests.HTTPError:
        # Fallback: get list detail which includes fields
        list_detail = client.get_list(list_id)
        fields = list_detail.get("fields", [])

    if fields:
        print(f"  Found {len(fields)} field(s):")
        for f in fields:
            print(f"    - {f.get('name', '?')} (type: {f.get('value_type', '?')}, id: {f.get('id', '?')})")
    else:
        print("  No custom fields found on this list.")
    return fields


def find_status_field(fields: list[dict]) -> dict | None:
    """Find the status/dropdown field in the list fields."""
    for f in fields:
        name = f.get("name", "").lower()
        if name in ("status", "deal status", "stage", "pipeline stage"):
            return f
    # Fallback: look for any dropdown type field with "status" in name
    for f in fields:
        if "status" in f.get("name", "").lower():
            return f
    return None


def set_status_outbound(
    client: AffinityClient,
    fields: list[dict],
    entity_id: int,
) -> bool:
    """Set the status field to 'outbound' on a list entry."""
    status_field = find_status_field(fields)
    if not status_field:
        print("  [WARN] No status field found. Skipping status update.")
        print("  Available fields:", [f.get("name") for f in fields])
        return False

    field_id = status_field["id"]
    # Try different casings
    for value in ["Outbound", "outbound", "OUTBOUND"]:
        try:
            client.create_field_value(field_id, entity_id, value)
            print(f"  Status set to '{value}'.")
            return True
        except requests.HTTPError:
            continue

    # If dropdown values failed, try setting as-is
    try:
        client.create_field_value(field_id, entity_id, "Outbound")
        print("  Status set to 'Outbound'.")
        return True
    except requests.HTTPError as e:
        print(f"  [WARN] Could not set status: {e}")
        return False


def draft_outreach_message(
    founder_first_name: str,
    company_name: str | None,
    your_name: str,
) -> str:
    """Draft a personalized LinkedIn outreach message."""
    company_mention = f" at {company_name}" if company_name else ""
    message = dedent(f"""\
        Hi {founder_first_name},

        I came across your work{company_mention} and found it really compelling. \
I'd love to learn more about what you're building and explore whether \
there might be a fit for us to work together.

        Would you be open to a brief chat this week or next?

        Best,
        {your_name}""")
    return message


# ─── Main CLI ───────────────────────────────────────────────────────────────


def main():
    parser = argparse.ArgumentParser(
        description="VC Lead Intake Workflow — process new founder/company leads",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=dedent("""\
            Examples:
              %(prog)s --company "Acme Corp" --founder "Jane Doe"
              %(prog)s --company-url "https://acme.com" --linkedin "https://linkedin.com/in/janedoe"
              %(prog)s --founder "Jane Doe" --email "jane@acme.com"
              %(prog)s --discover-fields
        """),
    )
    parser.add_argument("--company", help="Company name")
    parser.add_argument("--company-url", help="Company website URL")
    parser.add_argument("--founder", help="Founder full name")
    parser.add_argument("--linkedin", help="Founder LinkedIn profile URL")
    parser.add_argument("--email", help="Founder email address")
    parser.add_argument(
        "--discover-fields",
        action="store_true",
        help="Just discover and display the custom fields on the Deals list, then exit",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would happen without making changes in Affinity",
    )
    parser.add_argument(
        "--skip-outreach",
        action="store_true",
        help="Skip the LinkedIn outreach step",
    )

    args = parser.parse_args()

    # Validate: at least one identifier is required
    if not args.discover_fields and not any(
        [args.company, args.company_url, args.founder, args.linkedin]
    ):
        parser.error(
            "Provide at least one of: --company, --company-url, --founder, --linkedin"
        )

    client = AffinityClient(AFFINITY_API_KEY)

    # ── Find Deals list ──
    print(f"\nLooking for '{DEALS_LIST_NAME}' list in Affinity...")
    deals_list = client.find_list_by_name(DEALS_LIST_NAME)
    if not deals_list:
        print(f"ERROR: Could not find a list named '{DEALS_LIST_NAME}' in Affinity.")
        print("Available lists:")
        for lst in client.get_lists():
            print(f"  - {lst['name']} (ID: {lst['id']})")
        print(
            f"\nSet AFFINITY_DEALS_LIST_NAME in your .env to match your list name."
        )
        sys.exit(1)

    list_id = deals_list["id"]
    print(f"  Found: '{deals_list['name']}' (ID: {list_id})")

    # ── Discover fields mode ──
    fields = discover_list_fields(client, list_id)
    if args.discover_fields:
        return

    # ── Resolve inputs ──
    company_name = args.company
    company_url = args.company_url
    founder_name = args.founder
    linkedin_url = args.linkedin
    email = args.email

    # Try to extract founder name from LinkedIn if not provided
    if not founder_name and linkedin_url:
        extracted = extract_linkedin_name(linkedin_url)
        if extracted:
            founder_name = f"{extracted[0]} {extracted[1]}".strip()
            print(f"  Extracted founder name from LinkedIn: {founder_name}")

    # Extract domain from company URL
    domain = extract_domain_from_url(company_url) if company_url else None

    print("\n" + "=" * 60)
    print("LEAD INTAKE WORKFLOW")
    print("=" * 60)
    print(f"  Company:  {company_name or '—'}")
    print(f"  URL:      {company_url or '—'}")
    print(f"  Domain:   {domain or '—'}")
    print(f"  Founder:  {founder_name or '—'}")
    print(f"  Email:    {email or '—'}")
    print(f"  LinkedIn: {linkedin_url or '—'}")
    print("=" * 60)

    # ── Step 1: Check if already in CRM ──
    print("\n[1/5] Checking if lead already exists in CRM...")
    found_org, found_person = check_existing_in_crm(
        client, company_name, company_url, founder_name
    )

    if found_org or found_person:
        print("\n  *** LEAD ALREADY EXISTS IN CRM ***")
        if found_org:
            print(f"  Organization: {found_org['name']} (ID: {found_org['id']})")
        if found_person:
            fn = found_person.get("first_name", "")
            ln = found_person.get("last_name", "")
            print(f"  Person: {fn} {ln} (ID: {found_person['id']})")
        print("\n  No further action needed. Exiting.")
        return

    print("  Lead NOT found in CRM. Proceeding with intake...")

    if args.dry_run:
        print("\n  [DRY RUN] Would perform the following:")
        print(f"    - Create organization: {company_name or domain or '(skipped)'}")
        print(f"    - Create person: {founder_name or '(skipped)'}")
        print(f"    - Add to '{DEALS_LIST_NAME}' list")
        print("    - Set status to 'Outbound'")
        print("    - Create 2-week reminder: 'answer?'")
        if not args.skip_outreach and linkedin_url:
            print(f"    - Open LinkedIn: {linkedin_url}")
            print("    - Draft outreach message")
        return

    # ── Step 2: Create organization & person in Affinity ──
    print("\n[2/5] Creating entries in Affinity...")
    org_id = None
    person_id = None

    if company_name or domain:
        org_name = company_name or domain
        print(f"  Creating organization: {org_name}...")
        org = client.create_organization(org_name, domain=domain)
        org_id = org["id"]
        print(f"  Created organization (ID: {org_id})")

    if founder_name:
        name_parts = founder_name.strip().split(" ", 1)
        first_name = name_parts[0]
        last_name = name_parts[1] if len(name_parts) > 1 else ""
        emails = [email] if email else None
        org_ids = [org_id] if org_id else None
        print(f"  Creating person: {first_name} {last_name}...")
        person = client.create_person(
            first_name, last_name, emails=emails, organization_ids=org_ids
        )
        person_id = person["id"]
        print(f"  Created person (ID: {person_id})")

    # ── Step 3: Add to Deals list ──
    print(f"\n[3/5] Adding to '{DEALS_LIST_NAME}' list...")
    entity_id = org_id or person_id
    if not entity_id:
        print("  [ERROR] No entity to add. Need at least a company or founder.")
        sys.exit(1)

    entry = client.create_list_entry(list_id, entity_id)
    entry_id = entry.get("id")
    print(f"  Added to list (entry ID: {entry_id})")

    # ── Step 4: Set status to outbound ──
    print("\n[4/5] Setting status to 'Outbound'...")
    set_status_outbound(client, fields, entity_id)

    # ── Step 5: Create 2-week reminder ──
    print("\n[5/5] Creating 2-week reminder: 'answer?'...")
    reminder_date = datetime.now() + timedelta(weeks=2)
    print(f"  Reminder date: {reminder_date.strftime('%Y-%m-%d')}")
    client.create_reminder(
        person_id=person_id,
        organization_id=org_id,
        content="answer?",
        remind_at=reminder_date.isoformat(),
    )
    print("  Reminder created.")

    # ── Outreach ──
    if not args.skip_outreach:
        print("\n" + "=" * 60)
        print("OUTREACH")
        print("=" * 60)

        founder_first = (founder_name or "").split()[0] if founder_name else "there"
        your_name = YOUR_NAME or "[Your Name]"

        if linkedin_url:
            print(f"\n  Opening LinkedIn profile: {linkedin_url}")
            webbrowser.open(linkedin_url)

        message = draft_outreach_message(founder_first, company_name, your_name)
        print("\n  --- Draft outreach message (copy & paste) ---\n")
        print(message)
        print("\n  --- End of message ---")

        if email:
            print(f"\n  Founder email: {email}")
            print("  You can also use this email for direct outreach.")

    # ── Summary ──
    print("\n" + "=" * 60)
    print("INTAKE COMPLETE")
    print("=" * 60)
    print(f"  Organization ID: {org_id or '—'}")
    print(f"  Person ID:       {person_id or '—'}")
    print(f"  List Entry ID:   {entry_id or '—'}")
    print(f"  Status:          Outbound")
    print(f"  Reminder:        {reminder_date.strftime('%Y-%m-%d')} — 'answer?'")
    print("=" * 60)


if __name__ == "__main__":
    main()
