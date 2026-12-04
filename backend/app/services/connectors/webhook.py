"""Webhook connector: signed HTTP POST with retries and exponential backoff."""
import ipaddress
import json
import re
import socket
import time
from typing import Callable, Optional
from urllib.parse import urlsplit

import requests

from app.services.connectors.base import FAILED, SUCCESS, BaseConnector, DeliveryResult
from app.services.connectors.signing import (
    EVENT_HEADER,
    PAYLOAD_VERSION_HEADER,
    SIGNATURE_HEADER,
    sign,
)


class WebhookURLError(ValueError):
    """An endpoint MediScan will not send invoices to."""


def check_webhook_url(url: Optional[str], allow_private: bool = False, resolve: bool = True) -> str:
    """The endpoint, trimmed, or WebhookURLError saying what is wrong with it.

    Only http(s) with a host. Unless the install allows it (a self-hosted
    MediScan beside its ERP), never an address on MediScan's own network:
    loopback, private, link-local or reserved - a cloud server would otherwise
    post a shop's invoices into its own infrastructure. A name that does not
    resolve yet is allowed; the connection test reports it.
    """
    url = (url or "").strip()
    if not url:
        raise WebhookURLError("Enter the ERP's endpoint URL.")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise WebhookURLError("The endpoint must be a web address starting with https:// (or http://).")
    if parts.username or parts.password:
        raise WebhookURLError("Do not put a user name or password in the URL; use the signing secret.")
    if allow_private:
        return url
    host = parts.hostname
    addresses = []
    try:
        addresses = [ipaddress.ip_address(host)]
    except ValueError:
        if host.lower() == "localhost" or host.lower().endswith(".localhost"):
            raise WebhookURLError("This MediScan server cannot send to its own address (localhost).")
        if resolve:
            try:
                infos = socket.getaddrinfo(host, parts.port or (443 if parts.scheme == "https" else 80),
                                           proto=socket.IPPROTO_TCP)
                addresses = [ipaddress.ip_address(info[4][0].split("%")[0]) for info in infos]
            except (socket.gaierror, UnicodeError, ValueError):
                addresses = []
    for address in addresses:
        if (address.is_private or address.is_loopback or address.is_link_local
                or address.is_reserved or address.is_multicast or address.is_unspecified):
            raise WebhookURLError(
                f"{host} is a private network address. This MediScan server cannot reach it; "
                "use the ERP's public HTTPS address, or a MediScan installed on the same network.")
    return url


def explain(result: DeliveryResult) -> str:
    """What a delivery or test outcome means, for the person setting it up."""
    code, body = result.response_code, (result.response_body or "").strip()
    kind = (result.detail or {}).get("error")
    if result.status == SUCCESS:
        if result.delivery_state == "imported":
            return f"Connected. The ERP imported it as {result.external_reference}."
        return "Connected. The ERP endpoint accepted the message (HTTP %s)." % code
    if kind == "url":
        return body
    if kind == "dns":
        return "The ERP's address could not be found (DNS). Check the host name in the URL."
    if kind == "ssl":
        if "wrong version number" in body.lower() or "wrong_version_number" in body.lower():
            # An https:// address on a port that answers plain HTTP.
            return ("The ERP does not use HTTPS at this address and port. Ask your ERP provider for its "
                    "HTTPS address, or enable HTTPS on the endpoint.")
        return "The ERP's HTTPS certificate is not valid or not trusted. Install a valid certificate on the endpoint."
    if kind == "timeout":
        return "The ERP did not answer within 10 seconds. Check the endpoint is running and reachable from the internet."
    if kind == "connect":
        return "Could not connect to the ERP. Check the URL, that the endpoint is running, and that its firewall allows MediScan."
    if code in (401, 403):
        return f"The ERP refused the signature (HTTP {code}). Enter the same signing secret in MediScan and in the ERP."
    if code == 404:
        return "The ERP has no endpoint at this URL (HTTP 404). Check the path."
    if code in (301, 302, 303, 307, 308):
        return f"The ERP redirected the request (HTTP {code}). Enter the final https:// address."
    if code == 405:
        return "The ERP endpoint does not accept POST requests (HTTP 405)."
    if code is not None and 200 <= code < 300:
        reason = ""
        try:
            reason = str((json.loads(body) or {}).get("reason") or "")
        except (ValueError, TypeError, AttributeError):
            pass
        return "The ERP rejected it" + (f": {reason}" if reason else ".")
    if code is not None and code >= 500:
        return f"The ERP endpoint had an error (HTTP {code}). Check its logs."
    if code is not None:
        return f"The ERP answered HTTP {code}." + (f" {body[:200]}" if body else "")
    return body or "The ERP could not be reached."


_TECHNICAL = re.compile(r"ConnectionPool|Max retries|Error\(|Errno|Traceback|urllib3|requests\.|_ssl\.c|"
                        r"Exception|object at 0x", re.I)


def _kind_from_text(text: str) -> str:
    """The kind of failure a stored delivery's error text records."""
    low = text.lower()
    if "ssl" in low or "certificate" in low:
        return "ssl"
    if "timed out" in low or "timeout" in low:
        return "timeout"
    if ("name or service not known" in low or "getaddrinfo" in low or "nodename" in low
            or "name resolution" in low or "no address" in low):
        return "dns"
    return "connect"


def delivery_message(connector_type: Optional[str], status: str, delivery_state: Optional[str],
                     response_code: Optional[int], response_body: Optional[str],
                     external_reference: Optional[str] = None) -> Optional[str]:
    """A failed delivery's reason in plain words, for the person who sent it -
    never the raw error. None for a delivery that did not fail."""
    if status != FAILED and delivery_state != "failed":
        return None
    body = (response_body or "").strip()
    if connector_type != "webhook":
        if not body or _TECHNICAL.search(body):
            return "The file could not be created. Check the connection's settings, or contact MediScan support."
        return body
    kind = None
    if response_code is None:
        kind = _kind_from_text(body) if _TECHNICAL.search(body) else "url"
        if kind == "url" and not body:
            return "The ERP could not be reached. Check the connection's address."
    result = DeliveryResult(status=FAILED, delivery_state=delivery_state, response_code=response_code,
                            response_body=body, external_reference=external_reference,
                            detail={"error": kind} if kind else {})
    message = explain(result)
    return message if not _TECHNICAL.search(message) else "The ERP could not be reached. Check the connection."


def _error_kind(exc: Exception) -> str:
    if isinstance(exc, requests.exceptions.SSLError):
        return "ssl"
    if isinstance(exc, requests.exceptions.Timeout):
        return "timeout"
    if isinstance(exc, requests.exceptions.ConnectionError):
        text = str(exc).lower()
        if "name or service not known" in text or "getaddrinfo" in text or "nodename" in text \
                or "name resolution" in text or "no address" in text:
            return "dns"
        return "connect"
    return "request"


class WebhookConnector(BaseConnector):
    type = "webhook"

    def __init__(
        self,
        config: dict,
        secret: Optional[str] = None,
        http_post: Optional[Callable] = None,
        sleep: Optional[Callable] = None,
        max_attempts: int = 3,
        base_backoff: float = 0.5,
        timeout: float = 10.0,
        allow_private: Optional[bool] = None,
    ):
        self.url = (config or {}).get("url")
        self.secret = secret
        self.http_post = http_post or requests.post
        # Redirects are refused only on the real sender; an injected one is
        # a test double with requests.post's basic signature.
        self.post_options = {} if http_post else {"allow_redirects": False}
        self.sleep = sleep or time.sleep
        self.max_attempts = max_attempts
        self.base_backoff = base_backoff
        self.timeout = timeout
        if allow_private is None:
            from app.config import settings
            allow_private = settings.webhook_allow_private_hosts
        self.allow_private = allow_private

    def test(self) -> DeliveryResult:
        """One signed test.ping, no retries: the person waits on the answer."""
        attempts, self.max_attempts = self.max_attempts, 1
        try:
            return self.deliver({
                "payload_version": "1.0",
                "event": "test.ping",
                "test": True,
                "document_id": None,
                "shop_id": getattr(self, "shop_id", None),
                "data": {},
            })
        finally:
            self.max_attempts = attempts

    def deliver(self, payload: dict) -> DeliveryResult:
        if not self.url:
            return DeliveryResult(status=FAILED, response_body="Webhook URL not configured.",
                                  detail={"error": "url"})
        try:
            check_webhook_url(self.url, allow_private=self.allow_private)
        except WebhookURLError as exc:
            return DeliveryResult(status=FAILED, delivery_state="failed", response_body=str(exc),
                                  detail={"error": "url"})

        body = json.dumps(payload, default=str).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            PAYLOAD_VERSION_HEADER: str(payload.get("payload_version", "1.0")),
            EVENT_HEADER: str(payload.get("event", "document.approved")),
        }
        if self.secret:
            headers[SIGNATURE_HEADER] = sign(self.secret, body)

        last_code: Optional[int] = None
        last_body: Optional[str] = None
        last_kind: Optional[str] = None
        for attempt in range(1, self.max_attempts + 1):
            try:
                # Never follow a redirect: it would resend a signed invoice to
                # wherever the endpoint points, unchecked.
                resp = self.http_post(self.url, data=body, headers=headers, timeout=self.timeout,
                                      **self.post_options)
                last_kind = None
                last_code = getattr(resp, "status_code", None)
                last_body = (getattr(resp, "text", "") or "")[:2000]
                if last_code is not None and 200 <= last_code < 300:
                    try:
                        receipt = json.loads(last_body)
                    except (ValueError, TypeError):
                        receipt = None
                    if isinstance(receipt, dict):
                        state = receipt.get("status")
                        if state in ("rejected", "failed", "error"):
                            return DeliveryResult(status=FAILED, delivery_state="failed", response_code=last_code,
                                                  response_body=last_body, attempts=attempt)
                        if state == "imported":
                            reference = receipt.get("external_reference")
                            if not isinstance(reference, str) or not reference.strip():
                                return DeliveryResult(status=FAILED, delivery_state="failed", response_code=last_code,
                                                      response_body="ERP reported imported without an external_reference.",
                                                      attempts=attempt)
                            return DeliveryResult(status=SUCCESS, delivery_state="imported",
                                                  external_reference=reference.strip(), response_code=last_code,
                                                  response_body=last_body, attempts=attempt)
                    return DeliveryResult(
                        status=SUCCESS, delivery_state="received", response_code=last_code,
                        response_body=last_body, attempts=attempt
                    )
                # A refusal or a wrong address will not change on a retry.
                if last_code is not None and 300 <= last_code < 500 and last_code not in (408, 429):
                    return DeliveryResult(status=FAILED, delivery_state="failed", response_code=last_code,
                                          response_body=last_body, attempts=attempt)
            except requests.RequestException as exc:
                last_body = str(exc)[:2000]
                last_kind = _error_kind(exc)

            if attempt < self.max_attempts:
                self.sleep(self.base_backoff * (2 ** (attempt - 1)))

        return DeliveryResult(
            status=FAILED, delivery_state="failed", response_code=last_code,
            response_body=last_body, attempts=self.max_attempts,
            detail={"error": last_kind} if last_kind else {},
        )
