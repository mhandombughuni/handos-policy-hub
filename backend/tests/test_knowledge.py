import os
from io import BytesIO
from uuid import uuid4

import pytest
from conftest import AUDIENCE, ISSUER
from fastapi.testclient import TestClient
from pydantic import SecretStr
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from sqlalchemy import text

from app.config import Settings
from app.main import create_app


def make_text_pdf():
    writer = PdfWriter()
    page = writer.add_blank_page(width=300, height=300)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
        }
    )
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 12 Tf 10 100 Td (Synthetic agroforestry report) Tj ET")
    page[NameObject("/Contents")] = stream
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def test_document_upload_versions_and_tenant_scoping(signed_token):
    url = os.getenv("HANDOS_TEST_DATABASE_URL")
    if not url:
        pytest.skip("A migrated database and restricted runtime role are required")
    app = create_app(
        Settings(
            database_url=SecretStr(url),
            oidc_issuer=ISSUER,
            oidc_audience=AUDIENCE,
            oidc_jwks_url=f"{ISSUER}/jwks",
        )
    )
    owner, other, reader = [f"synthetic-{uuid4()}" for _ in range(3)]

    def headers(subject):
        return {
            "Authorization": f"Bearer {signed_token(subject)}",
            "Content-Type": "text/plain",
        }

    def bearer(subject):
        return {"Authorization": f"Bearer {signed_token(subject)}"}

    root = "/api/v1/organizations"
    with TestClient(app) as client:

        def register(subject):
            response = client.post(
                root, headers=bearer(subject), json={"name": "Test NGO"}
            )
            assert response.status_code == 201
            return response.json()["id"]

        first_id, other_id = register(owner), register(other)
        invitations = f"{root}/{first_id}/invitations"
        invite = client.post(
            invitations, headers=bearer(owner), json={"email": f"{reader}@example.org"}
        ).json()
        assert (
            client.post(
                f"{invitations}/accept",
                headers=bearer(reader),
                json={"token": invite["token"]},
            ).status_code
            == 200
        )

        docs = f"{root}/{first_id}/documents"
        create = f"{docs}?title=Quarterly%20report"
        assert (
            client.post(create, headers=bearer(owner), content="text").status_code
            == 415
        )
        assert (
            client.post(create, headers=headers(owner), content=b"\xff").status_code
            == 422
        )
        assert (
            client.post(
                create, headers=headers(owner), content=b"x" * 262145
            ).status_code
            == 413
        )
        assert (
            client.post(create, headers=headers(reader), content="text").status_code
            == 403
        )

        created = client.post(
            create, headers=headers(owner), content="Original irrigation"
        )
        assert created.status_code == 201
        document_id = created.json()["id"]
        versions = f"{docs}/{document_id}/versions"
        assert (
            client.get(f"{docs}?q=irrigation", headers=bearer(reader)).json()[0][
                "version"
            ]
            == 1
        )
        updated = client.post(
            versions, headers=headers(owner), content="Updated nutrition"
        )
        assert updated.status_code == 201
        assert updated.json()["version"] == 2
        assert client.get(f"{docs}?q=irrigation", headers=bearer(reader)).json() == []
        assert (
            client.get(f"{docs}?q=nutrition", headers=bearer(reader)).json()[0][
                "version"
            ]
            == 2
        )
        download = client.get(f"{versions}/1", headers=bearer(reader))
        assert download.text == "Original irrigation"
        assert download.headers["cache-control"] == "no-store"
        assert client.get(f"{versions}/1", headers=bearer(other)).status_code == 404
        other_docs = f"{root}/{other_id}/documents"
        assert (
            client.get(f"{other_docs}?q=nutrition", headers=bearer(other)).json() == []
        )
        assert (
            client.post(
                f"{other_docs}/{document_id}/versions",
                headers=headers(other),
                content="other",
            ).status_code
            == 404
        )

        document = f"{docs}/{document_id}"
        readers = f"{document}/readers"
        assert (
            client.put(
                f"{document}/visibility",
                headers=bearer(reader),
                json={"restricted": True},
            ).status_code
            == 403
        )
        assert (
            client.put(
                f"{document}/visibility",
                headers=bearer(owner),
                json={"restricted": True},
            ).status_code
            == 200
        )
        assert client.get(f"{docs}?q=nutrition", headers=bearer(reader)).json() == []
        assert client.get(f"{versions}/1", headers=bearer(reader)).status_code == 404
        assert client.get(f"{versions}/1", headers=bearer(owner)).status_code == 200
        assert (
            client.put(
                readers,
                headers=bearer(owner),
                json={"subject": other},
            ).status_code
            == 404
        )
        for _ in range(2):
            assert (
                client.put(
                    readers,
                    headers=bearer(owner),
                    json={"subject": reader},
                ).status_code
                == 204
            )
        assert client.get(readers, headers=bearer(owner)).json() == [
            {"subject": reader}
        ]
        assert (
            client.get(f"{versions}/1", headers=bearer(reader)).text
            == "Original irrigation"
        )
        assert client.get(f"{docs}?q=nutrition", headers=bearer(reader)).json()[0][
            "restricted"
        ]
        assert (
            client.delete(
                readers,
                params={"subject": reader},
                headers=bearer(owner),
            ).status_code
            == 204
        )
        assert client.get(f"{versions}/2", headers=bearer(reader)).status_code == 404

        csv_headers = {**headers(owner), "Content-Type": "text/csv; charset=utf-8"}
        invalid_csv = "region,amount\r\nCentral"
        assert (
            client.post(versions, headers=csv_headers, content=invalid_csv).status_code
            == 422
        )
        malformed_csv = 'region,amount\r\n"Central,10'
        assert (
            client.post(
                versions,
                headers=csv_headers,
                content=malformed_csv,
            ).status_code
            == 422
        )
        csv_content = '\ufeffregion,amount\r\n"Central, East",10\r\n'
        imported = client.post(
            versions, headers=csv_headers, content=csv_content.encode()
        )
        assert imported.status_code == 201
        assert imported.json()["media_type"] == "text/csv"
        assert imported.json()["version"] == 3
        csv_download = client.get(f"{versions}/3", headers=bearer(owner))
        assert csv_download.headers["content-type"].startswith("text/csv")
        assert (
            csv_download.headers["content-disposition"]
            == 'attachment; filename="document.csv"'
        )
        assert csv_download.content == csv_content.encode()
        assert client.get(f"{versions}/3", headers=bearer(reader)).status_code == 404
        assert (
            client.get(f"{docs}?q=Central", headers=bearer(owner)).json()[0]["version"]
            == 3
        )
        assert (
            client.get(f"{versions}/1", headers=bearer(owner))
            .headers["content-type"]
            .startswith("text/plain")
        )

        pdf_headers = {**headers(owner), "Content-Type": "application/pdf"}
        assert (
            client.post(versions, headers=pdf_headers, content=b"invalid").status_code
            == 422
        )
        assert (
            client.post(
                versions,
                headers=pdf_headers,
                content=b"x" * (2 * 1024 * 1024 + 1),
            ).status_code
            == 413
        )
        blank = BytesIO()
        writer = PdfWriter()
        writer.add_blank_page(width=300, height=300)
        writer.write(blank)
        assert (
            client.post(
                versions, headers=pdf_headers, content=blank.getvalue()
            ).status_code
            == 422
        )
        pdf_content = make_text_pdf()
        imported = client.post(versions, headers=pdf_headers, content=pdf_content)
        assert imported.status_code == 201
        assert imported.json()["media_type"] == "application/pdf"
        assert imported.json()["version"] == 4
        assert (
            client.get(f"{docs}?q=agroforestry", headers=bearer(owner)).json()[0][
                "version"
            ]
            == 4
        )
        assert client.get(f"{docs}?q=agroforestry", headers=bearer(reader)).json() == []
        pdf_download = client.get(f"{versions}/4", headers=bearer(owner))
        assert pdf_download.headers["content-type"] == "application/pdf"
        assert (
            pdf_download.headers["content-disposition"]
            == 'attachment; filename="document.pdf"'
        )
        assert pdf_download.content == pdf_content
        assert client.get(f"{versions}/4", headers=bearer(reader)).status_code == 404

        with app.state.engine.begin() as connection:
            assert (
                connection.scalar(text("SELECT count(*) FROM document_versions")) == 0
            )
            connection.execute(
                text("""
                SELECT set_config('handos.organization', :org, true),
                       set_config('handos.subject', :subject, true)
            """),
                {"org": first_id, "subject": other},
            )
            assert (
                connection.scalar(text("SELECT count(*) FROM document_versions")) == 0
            )
            connection.execute(
                text("SELECT set_config('handos.subject', :subject, true)"),
                {"subject": reader},
            )
            assert (
                connection.scalar(text("SELECT count(*) FROM document_versions")) == 0
            )
