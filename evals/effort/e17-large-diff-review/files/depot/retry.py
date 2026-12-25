import time

from depot.gateway import GatewayTimeout


def with_retry(call, attempts=3, wait=0.2):
    for attempt in range(1, attempts + 1):
        try:
            return call()
        except GatewayTimeout:
            if attempt == attempts:
                raise
            time.sleep(wait * attempt)
