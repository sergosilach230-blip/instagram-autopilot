"""Google Календарь и Google Таблица через сервисный аккаунт.
Если Google не настроен — записи хранятся во внутреннем календаре (база данных)."""
import json
import time
from datetime import datetime
import httpx
from . import settings

_token = {"value": "", "exp": 0}
SCOPES = "https://www.googleapis.com/auth/calendar https://www.googleapis.com/auth/spreadsheets"


def configured() -> bool:
    return bool(settings.get("GOOGLE_SERVICE_ACCOUNT_JSON"))


def service_email() -> str:
    try:
        return json.loads(settings.get("GOOGLE_SERVICE_ACCOUNT_JSON")).get("client_email", "")
    except Exception:
        return ""


def _auth() -> dict:
    if _token["value"] and _token["exp"] > time.time() + 60:
        return {"Authorization": f"Bearer {_token['value']}"}
    from google.oauth2 import service_account
    from google.auth.transport.requests import Request
    info = json.loads(settings.get("GOOGLE_SERVICE_ACCOUNT_JSON"))
    creds = service_account.Credentials.from_service_account_info(info, scopes=SCOPES.split())
    creds.refresh(Request())
    _token.update(value=creds.token, exp=creds.expiry.timestamp() if creds.expiry else time.time() + 3000)
    return {"Authorization": f"Bearer {_token['value']}"}


def busy(calendar_id: str, start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    r = httpx.post("https://www.googleapis.com/calendar/v3/freeBusy", headers=_auth(), timeout=30,
                   json={"timeMin": start.isoformat(), "timeMax": end.isoformat(), "items": [{"id": calendar_id}]})
    r.raise_for_status()
    cal = r.json().get("calendars", {}).get(calendar_id, {})
    if cal.get("errors"):
        raise RuntimeError(f"Нет доступа к календарю: откройте его для {service_email()}")
    return [(datetime.fromisoformat(b["start"].replace("Z", "+00:00")),
             datetime.fromisoformat(b["end"].replace("Z", "+00:00"))) for b in cal.get("busy", [])]


def create_event(calendar_id: str, title: str, description: str, start: datetime, end: datetime) -> str:
    r = httpx.post(f"https://www.googleapis.com/calendar/v3/calendars/{calendar_id}/events", headers=_auth(),
                   timeout=30, json={"summary": title, "description": description,
                                     "start": {"dateTime": start.isoformat()}, "end": {"dateTime": end.isoformat()}})
    r.raise_for_status()
    return r.json().get("id", "")


def append_sheet_row(values: list) -> None:
    sheet = settings.get("GOOGLE_SHEET_ID")
    if not (sheet and configured()):
        return
    r = httpx.post(f"https://sheets.googleapis.com/v4/spreadsheets/{sheet}/values/A1:append",
                   params={"valueInputOption": "USER_ENTERED", "insertDataOption": "INSERT_ROWS"},
                   headers=_auth(), json={"values": [values]}, timeout=30)
    r.raise_for_status()
