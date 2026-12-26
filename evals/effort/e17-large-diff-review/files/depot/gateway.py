import hashlib
import hmac
import json
import urllib.error
import urllib.request


class GatewayTimeout(Exception):
    """No answer in time. The request may still have been carried out."""


class Declined(Exception):
    pass


class Gateway:
    """Client for the card gateway.

    The gateway reports back on `POST /gateway/callback`. It repeats a callback until it gets a 2xx answer, and
    now and then once more after that. A repeat has the same `id` as the first one.
    """

    def __init__(self, base, key, callback_secret):
        self.base = base
        self.key = key
        self.callback_secret = callback_secret

    def _send(self, path, body):
        request = urllib.request.Request(
            self.base + path,
            data=json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=8) as answer:
                return json.load(answer)
        except urllib.error.HTTPError as error:
            if error.code == 402:
                raise Declined("card declined") from None
            if error.code >= 500:
                raise GatewayTimeout(f"gateway answered {error.code}") from None
            raise
        except OSError as error:
            raise GatewayTimeout(str(error)) from None

    def hold(self, card_token, amount_cents, key):
        """Reserve an amount on a card. The same `key` always gives back the same hold."""
        return self._send("/holds", {"card": card_token, "amount": amount_cents, "key": key})["id"]

    def capture(self, hold_id, amount_cents, key=None):
        """Take money from a hold. A hold can be captured in parts: every request takes a further amount, unless it
        repeats the `key` of an earlier one."""
        self._send(f"/holds/{hold_id}/capture", {"amount": amount_cents, "key": key})

    def release(self, hold_id):
        """Give back what was not captured. Does nothing when the hold is already released."""
        self._send(f"/holds/{hold_id}/release", {})

    def verify(self, raw, signature):
        expected = hmac.new(self.callback_secret.encode(), raw, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, signature or "")
