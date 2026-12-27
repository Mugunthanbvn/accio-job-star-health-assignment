"""Adapter for Starr's old SOAP system: sessions, retries and safe repeat submissions."""
import random
import threading
import time
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

import httpx

from . import config

NS = "http://starrhealth.example/core/v1"
SESSION_SECONDS = 270   # the server allows 300; leave early
SESSION_CALLS = 23      # the server allows 25
KNOWN_FAULTS = ("SESSION_EXPIRED", "POLICY_NOT_FOUND", "INVALID_REQUEST", "SYSTEM_BUSY")


class CoreError(Exception):
    def __init__(self, code: str, message: str = "", retry: bool = False):
        super().__init__(f"{code}: {message}" if message else code)
        self.code, self.retry = code, retry


class CoreClient:
    def __init__(self, transport=None, sleep=time.sleep):
        self.http = httpx.Client(timeout=25, transport=transport)
        self.sleep = sleep
        self.lock = threading.Lock()
        self.token, self.started, self.calls = None, 0.0, 0

    def _send(self, operation: str, values: dict) -> dict:
        body = "".join(f"<{k}>{escape(str(v))}</{k}>" for k, v in values.items())
        envelope = ('<?xml version="1.0" encoding="UTF-8"?>'
                    '<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body>'
                    f'<{operation} xmlns="{NS}">{body}</{operation}></soap:Body></soap:Envelope>')
        try:
            reply = self.http.post(config.CORE_URL, content=envelope.encode(), headers={
                "Content-Type": "text/xml; charset=utf-8", "SOAPAction": f'"{NS}/{operation}"'})
        except httpx.HTTPError as error:
            raise CoreError("NETWORK", type(error).__name__, retry=True)
        for code in KNOWN_FAULTS:
            if code in reply.text and "Fault" in reply.text:
                raise CoreError(code, retry=code == "SYSTEM_BUSY")
        if reply.status_code != 200 or "Fault" in reply.text:
            raise CoreError(f"HTTP_{reply.status_code}", reply.text[:200], retry=reply.status_code >= 500)
        # Keep only the leaf tags: <core:Plan>SMART</core:Plan> -> {"Plan": "SMART"}
        return {e.tag.split("}")[-1]: (e.text or "").strip() for e in ET.fromstring(reply.text).iter() if len(e) == 0}

    def _session(self) -> str:
        with self.lock:
            too_old = time.monotonic() - self.started > SESSION_SECONDS
            if not self.token or too_old or self.calls >= SESSION_CALLS:
                self.token = self._send("Login", dict(Username=config.CORE_USERNAME, Password=config.CORE_PASSWORD))["SessionToken"]
                self.started, self.calls = time.monotonic(), 0
            self.calls += 1
            return self.token

    def call(self, operation: str, attempts: int = 5, **values) -> dict:
        for attempt in range(1, attempts + 1):
            token = None
            try:
                token = self._session()
                return self._send(operation, dict(SessionToken=token, **values))
            except CoreError as error:
                if error.code == "SESSION_EXPIRED":
                    with self.lock:
                        if self.token == token:   # another thread may already have a new one
                            self.token = None
                elif not error.retry:
                    raise
                if attempt == attempts:
                    raise
                if error.code != "SESSION_EXPIRED":
                    self.sleep(min(2 ** attempt, 10) * random.uniform(0.3, 0.6))

    def get_policy(self, number: str) -> dict:
        return self.call("GetPolicy", PolicyNumber=number)

    def submit(self, claim_id: str, decision: str, amount: int, remarks: str, request_id: str) -> dict:
        """The same request_id always gives back the first result, so a retry can never pay twice."""
        return self.call("SubmitClaimDecision", ClaimId=claim_id, Decision=decision.upper(),
                         PayableAmount=amount, Remarks=remarks[:500], RequestId=request_id)

    def status(self, claim_id: str) -> dict:
        return self.call("GetClaimStatus", ClaimId=claim_id)


client = CoreClient()
