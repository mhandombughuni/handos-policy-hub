import json
from typing import Any

import httpx2


class OllamaUnavailable(Exception):
    pass


def post_json(endpoint: str, body: dict[str, Any], max_bytes: int) -> object:
    try:
        with (
            httpx2.Client(timeout=30, trust_env=False) as client,
            client.stream("POST", endpoint, json=body) as response,
        ):
            response.raise_for_status()
            payload = bytearray()
            for chunk in response.iter_bytes():
                if len(payload) + len(chunk) > max_bytes:
                    raise ValueError("Oversized model response")
                payload.extend(chunk)
        return json.loads(payload)
    except (httpx2.HTTPError, ValueError):
        raise OllamaUnavailable from None
