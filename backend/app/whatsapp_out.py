"""Send a WhatsApp message from the Drishti number (Twilio). Only used for 'your worksheet is ready'; the webhook answers everything else in its reply."""
import logging

import httpx

log = logging.getLogger(__name__)


async def send_whatsapp(settings, phone: str, body: str) -> bool:
    """False (and a log line) when Twilio is not set up for sending or refuses; never raises."""
    if not (settings.twilio_account_sid and settings.twilio_auth_token and phone):
        return False
    try:
        async with httpx.AsyncClient(timeout=12) as c:
            r = await c.post(f"https://api.twilio.com/2010-04-01/Accounts/{settings.twilio_account_sid}/Messages.json",
                             auth=(settings.twilio_account_sid, settings.twilio_auth_token),
                             data={"From": settings.twilio_whatsapp_from, "To": f"whatsapp:{phone.lstrip('whatsapp:')}", "Body": body[:1500]})
        if r.status_code >= 300:
            log.warning("whatsapp send failed: %s %s", r.status_code, r.text[:200])
            return False
        return True
    except Exception as exc:
        log.warning("whatsapp send failed: %s", exc)
        return False
