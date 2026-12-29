"""Журнал действий: лента правок по разделам, фильтры, право."""

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from rest_framework.test import APIClient

from clients import services as clients
from clients.models import Client
from core import audit
from core.context import acting_user


@pytest.fixture
def boss(db):
    user = get_user_model().objects.create_user(
        username="boss", password="x", first_name="Анна", last_name="Ли"
    )
    user.user_permissions.add(Permission.objects.get(codename="view_audit_log"))
    return user


def test_feed_shows_who_changed_what(boss) -> None:
    with acting_user(boss):
        client = clients.save_client(Client(last_name="Петров"))
        client.last_name = "Петров-Водкин"
        client.save()
        client.save()  # только служебные поля — в ленту не попадает
    rows = [r for r in audit.feed(section="clients")["rows"] if "Петров" in r["title"]]
    assert [r["action"] for r in rows] == ["изменил", "создал"]
    change = rows[0]["changes"][0]
    assert change["old"] == "Петров" and change["new"] == "Петров-Водкин"
    assert rows[0]["user"] == "Анна Ли" and rows[0]["link"] == f"/clients/{client.pk}"
    assert audit.feed(section="invoices")["rows"] == []
    assert audit.feed(user="00000000-0000-0000-0000-000000000000")["rows"] == []


def test_api_needs_permission(boss) -> None:
    api = APIClient()
    api.force_authenticate(get_user_model().objects.create_user(username="nobody", password="x"))
    assert api.get("/api/core/audit/").status_code == 403
    api.force_authenticate(boss)
    resp = api.get("/api/core/audit/", {"section": "clients"})
    assert resp.status_code == 200 and "users" in resp.data and resp.data["sections"]
    assert api.get("/api/core/audit/", {"from": "вчера"}).status_code == 400
