"""Telephony adapters behind one provider interface.

Modes:
- text_simulation: no external provider; the LangGraph workflow runs through
  in-app DTMF/text responses.
- in_app_voice: WebRTC/LiveKit in-app call invitation; transcript uses the same
  workflow. Browser speech (Web Speech API) is the light development fallback.
- telephone: real phone call through Twilio (implemented below) or Exotel
  (same interface; adapter skeleton + documented payload). Requires provider
  credentials; never claimed successful without a real test call.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
from typing import Any
from urllib.parse import urlencode

import httpx

from app.core.config import settings


def provider_for_mode(mode: str) -> str:
    if mode == "telephone":
        if settings.twilio_account_sid and settings.twilio_auth_token:
            return "twilio"
        if settings.exotel_account_sid and settings.exotel_api_key:
            return "exotel"
        return "simulation"
    if mode == "in_app_voice":
        return "in_app"
    return "simulation"


class TelephonyAdapter:
    name = "base"

    async def initiate_call(self, *, to_number: str, attempt_id: str, webhook_base: str) -> dict[str, Any]:
        raise NotImplementedError

    def validate_webhook(self, *, url: str, params: dict[str, Any], headers: dict[str, str]) -> bool:
        raise NotImplementedError


class SimulationAdapter(TelephonyAdapter):
    """Text simulation mode: no external calls, same workflow."""

    name = "simulation"

    async def initiate_call(self, *, to_number: str, attempt_id: str, webhook_base: str) -> dict[str, Any]:
        return {
            "ok": True,
            "simulated": True,
            "provider_call_id": f"sim-{attempt_id[:8]}",
            "detail": "Text simulation mode: answer the confirmation call inside the app.",
        }

    def validate_webhook(self, *, url: str, params: dict[str, Any], headers: dict[str, str]) -> bool:
        return True


class TwilioAdapter(TelephonyAdapter):
    """Real telephone calls through the Twilio Programmable Voice REST API."""

    name = "twilio"

    def _auth_header(self) -> str:
        token = base64.b64encode(
            f"{settings.twilio_account_sid}:{settings.twilio_auth_token}".encode()
        ).decode()
        return f"Basic {token}"

    async def initiate_call(self, *, to_number: str, attempt_id: str, webhook_base: str) -> dict[str, Any]:
        if not (
            settings.twilio_account_sid
            and settings.twilio_auth_token
            and settings.twilio_phone_number
        ):
            return {"ok": False, "error": "twilio_credentials_missing"}
        url = f"https://api.twilio.com/2010-04-01/Accounts/{settings.twilio_account_sid}/Calls.json"
        data = {
            "To": to_number,
            "From": settings.twilio_phone_number,
            "Url": f"{webhook_base}/api/calls/twilio/voice?attempt_id={attempt_id}",
            "StatusCallback": f"{webhook_base}/api/calls/twilio/status?attempt_id={attempt_id}",
            "MachineDetection": "Enable",
        }
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                res = await client.post(url, data=data, headers={"Authorization": self._auth_header()})
            if res.status_code >= 400:
                return {"ok": False, "error": f"twilio_http_{res.status_code}", "detail": res.text[:200]}
            payload = res.json()
            return {"ok": True, "simulated": False, "provider_call_id": payload.get("sid")}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]}

    def validate_webhook(self, *, url: str, params: dict[str, Any], headers: dict[str, str]) -> bool:
        token = settings.twilio_auth_token
        if not token:
            return False
        signature = headers.get("X-Twilio-Signature") or headers.get("x-twilio-signature")
        if not signature:
            return False
        payload = url + "".join(f"{k}{params[k]}" for k in sorted(params))
        digest = hmac.new(token.encode(), payload.encode(), hashlib.sha1).digest()
        expected = base64.b64encode(digest).decode()
        return hmac.compare_digest(expected, signature)


class ExotelAdapter(TelephonyAdapter):
    """Exotel adapter using the same provider interface (connects via Exotel Connect API)."""

    name = "exotel"

    async def initiate_call(self, *, to_number: str, attempt_id: str, webhook_base: str) -> dict[str, Any]:
        if not (
            settings.exotel_account_sid
            and settings.exotel_api_key
            and settings.exotel_api_token
        ):
            return {"ok": False, "error": "exotel_credentials_missing"}
        url = f"https://api.exotel.com/v1/Accounts/{settings.exotel_account_sid}/Calls/connect.json"
        data = {
            "From": to_number,
            "CallerId": settings.exotel_account_sid,
            "Url": f"http://my.exotel.com/{settings.exotel_account_sid}/exoml/start_voice/{attempt_id}",
            "StatusCallback": f"{webhook_base}/api/calls/exotel/status?attempt_id={attempt_id}",
        }
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                res = await client.post(
                    url, data=data, auth=(settings.exotel_api_key, settings.exotel_api_token)
                )
            if res.status_code >= 400:
                return {"ok": False, "error": f"exotel_http_{res.status_code}", "detail": res.text[:200]}
            payload = res.json()
            call = (payload.get("Call") or {}) if isinstance(payload, dict) else {}
            return {"ok": True, "simulated": False, "provider_call_id": call.get("Sid")}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]}

    def validate_webhook(self, *, url: str, params: dict[str, Any], headers: dict[str, str]) -> bool:
        secret = settings.exotel_api_token
        if not secret:
            return False
        provided = headers.get("X-Exotel-Signature") or headers.get("x-exotel-signature")
        if not provided:
            return False
        payload = url + "?" + urlencode(sorted(params.items()))
        expected = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, provided)


def get_adapter(provider: str) -> TelephonyAdapter:
    if provider == "twilio":
        return TwilioAdapter()
    if provider == "exotel":
        return ExotelAdapter()
    return SimulationAdapter()


def twiml_greeting(text: str, action_url: str) -> str:
    safe = (
        text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    )
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>
  <Gather input="dtmf speech" numDigits="1" timeout="8" action="{action_url}" method="POST">
    <Say voice="alice">{safe}</Say>
  </Gather>
  <Say voice="alice">We did not receive any input. Goodbye.</Say>
  <Hangup/>
</Response>"""


def twiml_reply(text: str, action_url: str | None, hangup: bool) -> str:
    safe = (
        text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    )
    gather = ""
    if action_url and not hangup:
        gather = (
            f'<Gather input="dtmf speech" numDigits="1" timeout="8" action="{action_url}" method="POST">'
            f'<Say voice="alice">{safe}</Say></Gather>'
        )
    else:
        gather = f'<Say voice="alice">{safe}</Say><Hangup/>'
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<Response>{gather}</Response>'
