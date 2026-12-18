"""Open Google Sheets with the shared metatlas service account."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

GOOGLE_SERVICE_ACCOUNT_FILE = (
    "/global/cfs/cdirs/metatlas/.jgi_production_atlas_google_api_key_1d798f188868.json"
)
SCOPES = ["https://www.googleapis.com/auth/spreadsheets", "https://www.googleapis.com/auth/drive"]


def open_spreadsheet(spreadsheet_id: str, service_account_file: str = GOOGLE_SERVICE_ACCOUNT_FILE) -> Any:
    """Authorize with the service account and open a spreadsheet (a gspread ``Spreadsheet``)."""
    credential_path = Path(service_account_file)
    if not credential_path.is_file():
        raise FileNotFoundError(f"Google Sheets service account file not found: {credential_path}")

    import gspread
    from oauth2client.service_account import ServiceAccountCredentials

    credentials = ServiceAccountCredentials.from_json_keyfile_name(str(credential_path), SCOPES)
    return gspread.authorize(credentials).open_by_key(spreadsheet_id)


def open_worksheet(
    spreadsheet_id: str, worksheet_name: str, service_account_file: str = GOOGLE_SERVICE_ACCOUNT_FILE
) -> tuple[Any, Any]:
    """Open one worksheet of a spreadsheet. Returns ``(spreadsheet, worksheet)``."""
    spreadsheet = open_spreadsheet(spreadsheet_id, service_account_file)
    return spreadsheet, spreadsheet.worksheet(worksheet_name)


def service_account_email(service_account_file: str = GOOGLE_SERVICE_ACCOUNT_FILE) -> str:
    """The service account's address, which a spreadsheet must be shared with."""
    try:
        with open(service_account_file) as fh:
            return str(json.load(fh).get("client_email") or "")
    except (OSError, ValueError):
        return ""
