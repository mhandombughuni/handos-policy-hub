import json
import math
from collections.abc import Sequence

import httpx2

DIMENSIONS = 768
MAX_RESPONSE_BYTES = 2 * 1024 * 1024


class EmbeddingUnavailable(Exception):
    pass


class OllamaEmbeddings:
    def __init__(self, base_url: str, model: str) -> None:
        self.endpoint = f"{base_url.rstrip('/')}/api/embed"
        self.model = model

    def embed(self, inputs: Sequence[str]) -> list[list[float]]:
        try:
            with (
                httpx2.Client(timeout=30, trust_env=False) as client,
                client.stream(
                    "POST",
                    self.endpoint,
                    json={
                        "model": self.model,
                        "input": list(inputs),
                        "truncate": False,
                        "dimensions": DIMENSIONS,
                    },
                ) as response,
            ):
                response.raise_for_status()
                payload = bytearray()
                for chunk in response.iter_bytes():
                    if len(payload) + len(chunk) > MAX_RESPONSE_BYTES:
                        raise ValueError("Oversized embedding response")
                    payload.extend(chunk)
            vectors = json.loads(payload)["embeddings"]
            if not isinstance(vectors, list) or len(vectors) != len(inputs):
                raise ValueError("Wrong number of embeddings")
            return [normalize(vector) for vector in vectors]
        except (httpx2.HTTPError, ValueError, TypeError, KeyError, OverflowError):
            raise EmbeddingUnavailable from None


def normalize(vector: object) -> list[float]:
    if not isinstance(vector, list) or len(vector) != DIMENSIONS:
        raise ValueError("Invalid embedding dimensions")
    if any(type(value) not in (int, float) for value in vector):
        raise ValueError("Invalid embedding value")
    norm = math.hypot(*vector)
    if not math.isfinite(norm) or norm == 0:
        raise ValueError("Invalid embedding magnitude")
    return [float(value / norm) for value in vector]
