"""
Delete the synthetic audit row created during the 2026-12-29 security audit.

Removes `session_id = 'audit-synthetic-20261229'` from consultations (and related
tables) and `patient_id = 'TEST-SYNTHETIC-001'` from patients, reporting row
counts before and after.
"""

import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from supabase import create_client

load_dotenv(dotenv_path=Path(__file__).resolve().parent.parent.parent / ".env")

AUDIT_SESSION_ID = "audit-synthetic-20261229"
AUDIT_PATIENT_ID = "TEST-SYNTHETIC-001"


def _counts(client) -> dict[str, int]:
    c_resp = (
        client.table("consultations")
        .select("id", count="exact")
        .eq("session_id", AUDIT_SESSION_ID)
        .execute()
    )
    p_resp = (
        client.table("patients")
        .select("id", count="exact")
        .eq("patient_id", AUDIT_PATIENT_ID)
        .execute()
    )
    return {
        "consultations": c_resp.count or 0,
        "patients": p_resp.count or 0,
    }


def main() -> int:
    url = os.getenv("SUPABASE_URL", "").strip()
    key = (os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_KEY") or "").strip()

    if not url or not key:
        print("ERROR: SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are required.")
        return 2

    client = create_client(url, key)
    before = _counts(client)
    print(f"Before cleanup: {before}")

    client.table("audio_recordings").delete().eq("session_id", AUDIT_SESSION_ID).execute()
    client.table("fhir_transmissions").delete().eq("session_id", AUDIT_SESSION_ID).execute()
    client.table("consultations").delete().eq("session_id", AUDIT_SESSION_ID).execute()
    client.table("patients").delete().eq("patient_id", AUDIT_PATIENT_ID).execute()

    after = _counts(client)
    print(f"After cleanup:  {after}")
    return 0 if after["consultations"] == 0 and after["patients"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
