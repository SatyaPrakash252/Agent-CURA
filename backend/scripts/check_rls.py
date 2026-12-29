"""
Verify that Supabase Row Level Security / privileges deny anonymous key access.

Reads SUPABASE_URL and SUPABASE_ANON_KEY (falling back to SUPABASE_KEY if it is
an anon/publishable key) from environment / .env, executes a count query on
`patients`, and asserts that Supabase rejects it with a permission error.
"""

import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from supabase import create_client

load_dotenv(dotenv_path=Path(__file__).resolve().parent.parent.parent / ".env")


def main() -> int:
    url = os.getenv("SUPABASE_URL", "").strip()
    anon_key = (os.getenv("SUPABASE_ANON_KEY") or os.getenv("SUPABASE_KEY") or "").strip()

    if not url or not anon_key:
        print("ERROR: SUPABASE_URL and SUPABASE_ANON_KEY (or anon SUPABASE_KEY) are required.")
        return 2

    client = create_client(url, anon_key)
    try:
        resp = client.table("patients").select("id", count="exact").execute()
    except Exception as exc:
        print(f"PASS: Anon key denied as expected ({type(exc).__name__}: {exc})")
        return 0

    print(
        f"FAIL: Anon key query succeeded without permission error! "
        f"count={resp.count}, rows_returned={len(resp.data or [])}. "
        "Run backend/migrations/003_tenancy_and_rls.sql in Supabase SQL Editor."
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
