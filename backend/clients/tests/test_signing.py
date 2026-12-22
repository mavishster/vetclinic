"""Подпись на планшете и фото клиента."""

import base64
import io
from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient

from clients import services
from clients.models import Client, ClientContract, SignatureRequest, SigningStation
from core import services as core
from core.models import Attachment, PrintTemplate


def png_data_url() -> str:
    image = Image.new("RGBA", (300, 100), (255, 255, 255, 0))
    for x in range(20, 280):
        image.putpixel((x, 50), (0, 0, 0, 255))
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()


def jpeg(size=(1600, 1200)) -> SimpleUploadedFile:
    buffer = io.BytesIO()
    Image.new("RGB", size, (120, 140, 160)).save(buffer, "JPEG")
    return SimpleUploadedFile("photo.jpg", buffer.getvalue(), content_type="image/jpeg")


@pytest.fixture
def admin(db):
    return get_user_model().objects.create_superuser(
        username="adm", password="x", last_name="Орлова"
    )


@pytest.fixture
def station(db):
    role = Group.objects.create(name="Планшет подписи")
    core.set_special_permissions(role, {"clients.sign_on_station"})
    user = get_user_model().objects.create_user(username="tablet", password="x")
    user.groups.add(role)
    return SigningStation.objects.create(name="Стойка", user=user)


@pytest.fixture
def client_(db):
    return services.save_client(
        Client(last_name="Петров", first_name="Пётр"), [{"number": "+7 900 111-22-33"}]
    )


def template(name):
    return PrintTemplate.objects.get(kind="client_document", name__startswith=name)


def test_send_freezes_text_and_one_pending_per_station(admin, station, client_) -> None:
    first = services.send_for_signature(client_, template("Договор"), station, admin, "contract")
    second = services.send_for_signature(client_, template("Согласие"), station, admin, "consent")

    first.refresh_from_db()
    assert first.status == "cancelled" and second.status == "pending"
    assert "Петров Пётр" in second.html and "+7 900 111-22-33" in second.html
    assert len(second.content_hash) == 64
    assert services.pending_for(station) == second


def test_sign_contract_makes_pdf_in_client_files(admin, station, client_) -> None:
    contract = ClientContract.objects.create(
        client=client_, number="К-15", date=timezone.localdate()
    )
    request = services.send_for_signature(
        client_, template("Договор"), station, admin, "contract", contract
    )

    services.sign(request, station, png_data_url(), "127.0.0.1 · test")

    request.refresh_from_db()
    contract.refresh_from_db()
    assert request.status == "signed" and request.result_id
    assert contract.attachment_id == request.result_id
    pdf = Attachment.objects.get(pk=request.result_id)
    assert pdf.file.read().startswith(b"%PDF") and pdf.category.name == "Договор"
    with pytest.raises(services.SigningError, match="уже подписан"):
        services.sign(request, station, png_data_url())


def test_sign_rules(admin, station, client_) -> None:
    other_user = get_user_model().objects.create_user(username="tablet2", password="x")
    other = SigningStation.objects.create(name="Кабинет", user=other_user)
    request = services.send_for_signature(client_, template("Согласие"), station, admin, "consent")

    with pytest.raises(services.SigningError, match="другой планшет"):
        services.sign(request, other, png_data_url())
    with pytest.raises(services.SigningError, match="Подпись не получена"):
        services.sign(request, station, "data:image/png;base64,мусор")
    SignatureRequest.objects.filter(pk=request.pk).update(
        expires_at=timezone.now() - timedelta(minutes=1)
    )
    with pytest.raises(services.SigningError, match="истекло"):
        services.sign(request, station, png_data_url())


def test_consent_enables_photo_which_is_resized(admin, station, client_) -> None:
    with pytest.raises(services.ClientError, match="согласия"):
        services.save_photo(client_, jpeg())
    request = services.send_for_signature(client_, template("Согласие"), station, admin, "consent")
    services.sign(request, station, png_data_url())
    client_.refresh_from_db()

    photo = services.save_photo(client_, jpeg())

    assert client_.photo_consent_at and client_.photo == photo
    assert max(Image.open(photo.file).size) == 800


def test_station_api_and_isolation(admin, station, client_) -> None:
    staff = APIClient()
    staff.force_authenticate(admin)
    tablet = APIClient()
    tablet.force_authenticate(station.user)

    idle = tablet.get("/api/clients/signing/current/").json()
    sent = staff.post("/api/clients/signatures/", {"client": str(client_.pk), "template": str(template("Согласие").pk),
                                                   "station": str(station.pk), "purpose": "consent"}, format="json").json()  # fmt: skip
    shown = tablet.get("/api/clients/signing/current/").json()
    signed = tablet.post(
        "/api/clients/signing/sign/",
        {"id": shown["id"], "signature": png_data_url()},
        format="json",
    )
    status = staff.get(f"/api/clients/signatures/{sent['id']}/").json()
    photo = staff.post(
        f"/api/clients/clients/{client_.pk}/photo/", {"file": jpeg()}, format="multipart"
    )

    assert idle == {"station": "Стойка"}
    assert shown["title"].startswith("Согласие") and "Петров" in shown["html"]
    assert signed.status_code == 200 and status["status"] == "signed"
    assert photo.json()["photo"] and photo.json()["photo_consent_at"]
    assert (
        tablet.get(f"/api/clients/clients/{client_.pk}/").status_code == 403
    )  # планшету данные клиентов не видны
    assert staff.get("/api/clients/signing/current/").status_code == 403  # не планшет


def test_photo_on_station(admin, station, client_) -> None:
    from clients.models import PhotoRequest

    with pytest.raises(services.ClientError, match="согласия"):
        services.request_photo(client_, station, admin)
    sign = services.send_for_signature(client_, template("Согласие"), station, admin, "consent")
    services.sign(sign, station, png_data_url())
    client_.refresh_from_db()

    photo = services.request_photo(client_, station, admin)
    assert services.pending_photo_for(station) == photo
    services.take_photo_on_station(photo, station, jpeg())

    photo.refresh_from_db()
    client_.refresh_from_db()
    assert photo.status == PhotoRequest.Status.DONE and client_.photo == photo.result
    with pytest.raises(services.SigningError, match="уже сделан"):
        services.take_photo_on_station(photo, station, jpeg())


def test_photo_on_station_api(admin, station, client_) -> None:
    client_.photo_consent_at = timezone.now()
    client_.save()
    staff = APIClient()
    staff.force_authenticate(admin)
    tablet = APIClient()
    tablet.force_authenticate(station.user)

    asked = staff.post(
        "/api/clients/photo-requests/",
        {"client": str(client_.pk), "station": str(station.pk)},
        format="json",
    ).json()
    task = tablet.get("/api/clients/signing/current/").json()
    taken = tablet.post(
        "/api/clients/signing/photo/", {"id": task["id"], "file": jpeg()}, format="multipart"
    )
    status = staff.get(f"/api/clients/photo-requests/{asked['id']}/").json()

    assert task["task"] == "photo" and task["client_name"] == "Петров Пётр"
    assert taken.status_code == 200 and status["status"] == "done" and status["result"]
    assert (
        tablet.post(
            "/api/clients/photo-requests/",
            {"client": str(client_.pk), "station": str(station.pk)},
            format="json",
        ).status_code
        == 403
    )


def test_uploaded_html_is_never_shown_inline(admin, client_) -> None:
    api = APIClient()
    api.force_authenticate(admin)
    evil = SimpleUploadedFile("page.html", b"<script>alert(1)</script>", content_type="text/html")
    attachment = api.post(
        "/api/core/attachments/",
        {"owner_type": "clients.client", "owner_id": str(client_.pk), "file": evil},
        format="multipart",
    ).json()
    image = jpeg()
    picture = api.post(
        "/api/core/attachments/",
        {"owner_type": "clients.client", "owner_id": str(client_.pk), "file": image},
        format="multipart",
    ).json()

    html = api.get(f"/api/core/attachments/{attachment['id']}/download/")
    jpg = api.get(f"/api/core/attachments/{picture['id']}/download/")

    assert html["Content-Type"] == "application/octet-stream" and html[
        "Content-Disposition"
    ].startswith("attachment")
    assert (
        html["X-Content-Type-Options"] == "nosniff" and "sandbox" in html["Content-Security-Policy"]
    )
    assert jpg["Content-Type"] == "image/jpeg" and jpg["Content-Disposition"].startswith("inline")


def test_signed_contract_without_existing_one_creates_contract(admin, station, client_) -> None:
    assert not services.has_active_contract(client_)
    request = services.send_for_signature(client_, template("Договор"), station, admin, "contract")

    services.sign(request, station, png_data_url())

    request.refresh_from_db()
    contract = ClientContract.objects.get(client=client_)
    assert request.contract == contract and contract.attachment_id == request.result_id
    assert contract.number and contract.date == timezone.localdate()
    assert services.has_active_contract(client_)


def test_deleted_photo_file_is_not_shown(admin, station, client_) -> None:
    client_.photo_consent_at = timezone.now()
    client_.save()
    photo = services.save_photo(client_, jpeg())
    api = APIClient()
    api.force_authenticate(admin)
    assert api.get(f"/api/clients/clients/{client_.pk}/").json()["photo"] == str(photo.pk)

    photo.delete()  # удалили файл фото из «Файлов»

    assert api.get(f"/api/clients/clients/{client_.pk}/").json()["photo"] is None


def test_signed_documents_journal_filters(admin, station, client_) -> None:
    other = services.save_client(Client(last_name="Сидорова", first_name="Анна"))
    contract = services.send_for_signature(client_, template("Договор"), station, admin, "contract")
    services.sign(contract, station, png_data_url())
    services.send_for_signature(
        other, template("Согласие"), station, admin, "consent"
    )  # ждёт подписи
    api = APIClient()
    api.force_authenticate(admin)

    signed = api.get("/api/clients/signatures/?status=signed").json()
    consents = api.get("/api/clients/signatures/?purpose=consent").json()
    found = api.get("/api/clients/signatures/?search=сидор").json()

    assert [(r["client_name"], r["purpose_label"], r["status"]) for r in signed] == [
        ("Петров Пётр", "договор", "signed")
    ]
    assert (
        signed[0]["result"] and signed[0]["sent_by_name"] and len(signed[0]["content_hash"]) == 64
    )
    assert [r["client_name"] for r in consents] == ["Сидорова Анна"]
    assert [r["status"] for r in found] == ["pending"]


def _pet(owner, name, **fields):
    from clients.models import Breed, Pet, Species

    cats = Species.objects.get_or_create(name="Кошки")[0]
    breed = Breed.objects.get_or_create(species=cats, name="Метис")[0]
    return services.save_pet(Pet(owner=owner, name=name, species=cats, breed=breed, **fields))


def _pet_doc():
    return PrintTemplate.objects.create(
        kind="client_document", name="Заявление на эвтаназию",
        body="<p>{{ clinic.legal_name }}, в лице {{ clinic.director_in_person }}.</p>"
        "<p>Кличка {{ pet.name }}, {{ pet.species }}, пол {{ pet.sex }}, возраст {{ pet.age }}</p>",
    )  # fmt: skip


def test_document_about_one_pet_asks_which_pet(admin, station, client_) -> None:
    """Эвтаназия, передержка — про одного питомца: при нескольких выбирают, при одном — он сам."""
    from core.models import Clinic

    Clinic.objects.update(
        legal_name="ОсОО «Пирамида»", director_in_person="директора Малюковой Е. А."
    )
    doc = _pet_doc()
    barsik = _pet(client_, "Барсик", sex="male", sterilized=True)
    one = services.send_for_signature(client_, doc, station, admin)
    assert "Кличка Барсик, Кошки, пол самец, кастрирован" in one.html
    assert "ОсОО «Пирамида», в лице директора Малюковой Е. А." in one.html

    murka = _pet(client_, "Мурка", sex="female")
    with pytest.raises(services.SigningError, match="выберите питомца"):
        services.send_for_signature(client_, doc, station, admin)
    chosen = services.send_for_signature(client_, doc, station, admin, pet=murka)
    assert "Кличка Мурка" in chosen.html and chosen.pet == murka

    other = services.save_client(Client(last_name="Сидоров", first_name="Иван"), [])
    with pytest.raises(services.SigningError, match="другого клиента"):
        services.send_for_signature(other, doc, station, admin, pet=barsik)

    api = APIClient()
    api.force_authenticate(admin)
    listed = {
        t["name"]: t["needs_pet"] for t in api.get("/api/clients/signatures/templates/").json()
    }
    assert listed["Заявление на эвтаназию"] is True
    assert listed[template("Договор").name] is False


def test_preview_pdf_for_paper(admin, client_) -> None:
    """«Распечатать»: тот же документ PDF-ом без подписи; про питомца — с выбранным питомцем."""
    doc = _pet_doc()
    _pet(client_, "Барсик")
    murka = _pet(client_, "Мурка")
    api = APIClient()
    api.force_authenticate(admin)
    url = f"/api/clients/signatures/preview/?client={client_.pk}&template={doc.pk}"
    assert api.get(url).status_code == 400  # двое питомцев — какой?
    response = api.get(f"{url}&pet={murka.pk}")
    assert response.status_code == 200 and response["Content-Type"] == "application/pdf"
    assert response.content.startswith(b"%PDF")
