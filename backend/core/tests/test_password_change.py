"""Смена пароля: выданный администратором пароль сотрудник при входе меняет на свой."""

import pytest
from rest_framework.test import APIClient

from core import services
from core.models import User

pytestmark = pytest.mark.django_db


def _user() -> User:
    user = User(username="zimina", last_name="Зимина", first_name="Мария")
    return services.save_user_account(user, password="Vet48213")


def test_password_set_by_admin_must_be_changed_and_change_works() -> None:
    user = _user()
    assert user.must_change_password is True
    client = APIClient()
    assert (
        client.post(
            "/api/core/auth/login/", {"username": "zimina", "password": "Vet48213"}, format="json"
        ).status_code
        == 200
    )
    assert client.get("/api/core/me/").json()["must_change_password"] is True

    wrong = client.post(
        "/api/core/me/password/", {"password": "nope", "new_password": "Kotik2027!"}, format="json"
    )
    assert wrong.status_code == 400 and "password" in wrong.json()
    weak = client.post(
        "/api/core/me/password/",
        {"password": "Vet48213", "new_password": "12345678"},
        format="json",
    )
    assert weak.status_code == 400 and "new_password" in weak.json()

    ok = client.post(
        "/api/core/me/password/",
        {"password": "Vet48213", "new_password": "Kotik2027!"},
        format="json",
    )
    assert ok.status_code == 200
    assert (
        client.get("/api/core/me/").json()["must_change_password"] is False
    )  # сессия не оборвалась
    user.refresh_from_db()
    assert user.check_password("Kotik2027!") and not user.must_change_password
