import json
import os
from uuid import uuid4

import httpx2
import pytest
from conftest import AUDIENCE, ISSUER
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.config import Settings
from app.embeddings import DIMENSIONS, EmbeddingUnavailable, OllamaEmbeddings
from app.main import create_app


@pytest.fixture
def embedding_server(monkeypatch):
    requests = []
    chats = []
    real_client = httpx2.Client

    def respond(request):
        body = json.loads(request.content)
        if request.url.path == "/api/chat":
            assert body["stream"] is False
            assert "tools" not in body
            prompt = json.loads(body["messages"][1]["content"])
            chats.append(prompt)
            first = prompt["passages"][0]["text"]
            claims = [
                {
                    "statement": first,
                    "passage_id": 1,
                    "quote": first,
                }
            ]
            if prompt["question"] == "water fake citation":
                claims[0]["quote"] = "Invented quotation from a different document"
            if prompt["question"] == "water missing passage":
                claims[0]["passage_id"] = 6
            return httpx2.Response(
                200,
                json={
                    "done": True,
                    "done_reason": "stop",
                    "message": {"content": json.dumps({"claims": claims})},
                },
            )
        assert request.url.path == "/api/embed"
        requests.append(body["input"])
        assert body["dimensions"] == DIMENSIONS
        assert body["truncate"] is False
        vectors = []
        for value in body["input"]:
            signals = [1, 0] if "water" in value.lower() else [0, 1]
            vectors.append(signals + [0] * (DIMENSIONS - 2))
        if body["model"] == "invalid":
            vectors = [[1]]
        return httpx2.Response(200, json={"embeddings": vectors})

    def client(**kwargs):
        return real_client(transport=httpx2.MockTransport(respond), **kwargs)

    monkeypatch.setattr("app.ollama.httpx2.Client", client)
    return requests, chats


def test_embedding_client_rejects_wrong_dimensions(embedding_server):
    with pytest.raises(EmbeddingUnavailable):
        OllamaEmbeddings("http://localhost:11434", "invalid").embed(["water"])


def test_semantic_search_respects_permissions_and_current_version(
    signed_token,
    embedding_server,
):
    url = os.getenv("HANDOS_TEST_DATABASE_URL")
    if not url:
        pytest.skip("A migrated database and restricted runtime role are required")
    app = create_app(
        Settings(
            database_url=SecretStr(url),
            oidc_issuer=ISSUER,
            oidc_audience=AUDIENCE,
            oidc_jwks_url=f"{ISSUER}/jwks",
            ollama_url="http://localhost:11434",
            ollama_embedding_model="fixture",
            ollama_answer_model="fixture-answer",
        )
    )
    owner, member, outsider = [f"synthetic-{uuid4()}" for _ in range(3)]

    def auth(subject):
        return {"Authorization": f"Bearer {signed_token(subject)}"}

    embedding_requests, chats = embedding_server
    base = "/api/v1/organizations"
    with TestClient(app) as client:
        org = client.post(base, headers=auth(owner), json={"name": "Test NGO"})
        assert org.status_code == 201
        root = f"{base}/{org.json()['id']}"
        invite = client.post(
            f"{root}/invitations",
            headers=auth(owner),
            json={"email": f"{member}@example.org"},
        )
        assert invite.status_code == 201
        assert (
            client.post(
                f"{root}/invitations/accept",
                headers=auth(member),
                json={"token": invite.json()["token"]},
            ).status_code
            == 200
        )

        docs = f"{root}/documents"
        upload = {**auth(owner), "Content-Type": "text/plain"}

        def create(title, content, restricted):
            result = client.post(
                docs,
                headers=upload,
                content=content,
                params={"title": title, "restricted": restricted},
            )
            assert result.status_code == 201
            doc = f"{docs}/{result.json()['id']}"
            assert (
                client.post(f"{doc}/semantic-index", headers=auth(owner)).status_code
                == 200
            )
            return doc

        private = create("Water plan", "Water filtration findings", True)
        public = create("School plan", "Classroom attendance", False)
        assert len(embedding_requests) == 2
        assert (
            client.post(f"{private}/semantic-index", headers=auth(owner)).status_code
            == 200
        )
        assert len(embedding_requests) == 2
        assert (
            client.post(f"{private}/semantic-index", headers=auth(member)).status_code
            == 403
        )

        def search(subject):
            return client.post(
                f"{docs}/semantic-search",
                headers=auth(subject),
                json={"query": "water"},
            )

        assert search(outsider).status_code == 404
        assert len(embedding_requests) == 2
        assert [m["source_path"] for m in search(member).json()] == [
            f"{public}/versions/1"
        ]
        assert search(owner).json()[0]["source_path"] == f"{private}/versions/1"
        assert (
            client.put(
                f"{private}/readers",
                headers=auth(owner),
                json={"subject": member},
            ).status_code
            == 204
        )
        hit = search(member).json()[0]
        assert hit["source_path"] == f"{private}/versions/1"
        assert hit["distance"] == 0
        assert (
            client.get(hit["source_path"], headers=auth(member)).text == hit["passage"]
        )

        def answer(subject, question="water"):
            return client.post(
                f"{docs}/answers",
                headers=auth(subject),
                json={"question": question},
            )

        assert answer(outsider).status_code == 404
        assert chats == []
        result = answer(member)
        assert result.status_code == 200
        assert result.headers["cache-control"] == "no-store"
        citation = result.json()["claims"][0]["citation"]
        assert citation["quote"] == "Water filtration findings"
        assert citation["source_path"] == f"{private}/versions/1"
        assert answer(member, "water fake citation").status_code == 502
        assert answer(member, "water missing passage").status_code == 502

        assert (
            client.delete(
                f"{private}/readers",
                headers=auth(owner),
                params={"subject": member},
            ).status_code
            == 204
        )
        assert [m["source_path"] for m in search(member).json()] == [
            f"{public}/versions/1"
        ]

        assert (
            client.post(
                f"{private}/versions",
                headers=upload,
                content="Water budget revision",
            ).status_code
            == 201
        )
        assert [m["source_path"] for m in search(owner).json()] == [
            f"{public}/versions/1"
        ]
        assert (
            client.post(f"{private}/semantic-index", headers=auth(owner)).status_code
            == 200
        )
        after_revoke = answer(member)
        assert after_revoke.status_code == 200
        assert after_revoke.json()["claims"][0]["citation"]["source_path"] == (
            f"{public}/versions/1"
        )
        assert chats[-1]["passages"] == [
            {"passage_id": 1, "text": "Classroom attendance"}
        ]
        assert search(owner).json()[0]["source_path"] == f"{private}/versions/2"
