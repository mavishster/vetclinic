"""Клиенты и питомцы: модели данных.

Таблицы модуля — его личное дело: другие модули в них не пишут (PROJECT_PLAN, 4.3).
"""

import re
from typing import Any

from django.conf import settings
from django.contrib.postgres.indexes import GinIndex
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models.functions import Lower

from core.fields import MoneyField
from core.models import (
    Attachment,
    BaseModel,
    ClinicScopedModel,
    Directory,
    Document,
    LedgerEntry,
)

# --- Справочники -------------------------------------------------------------------


class Species(Directory):
    """Вид животного: кошки, собаки, грызуны…"""

    class Meta(Directory.Meta):
        verbose_name = "вид животного"
        verbose_name_plural = "виды животных"


class Breed(Directory):
    """Порода. Название уникально в пределах вида: «Метис» может быть и у кошек, и у собак."""

    unique_within = ("species",)

    species = models.ForeignKey(
        Species, verbose_name="вид", on_delete=models.PROTECT, related_name="breeds"
    )

    class Meta(Directory.Meta):
        verbose_name = "порода"
        verbose_name_plural = "породы"
        constraints = [
            models.UniqueConstraint(
                "species",
                Lower("name"),
                condition=models.Q(is_deleted=False),
                name="clients_breed_unique_name_in_species",
            )
        ]


class Color(Directory):
    """Окрас животного."""

    class Meta(Directory.Meta):
        verbose_name = "окрас"
        verbose_name_plural = "окрасы"


class City(Directory):
    class Meta(Directory.Meta):
        verbose_name = "город"
        verbose_name_plural = "города"


class Street(Directory):
    """Улица. Название уникально в пределах города."""

    unique_within = ("city",)

    city = models.ForeignKey(
        City, verbose_name="город", on_delete=models.PROTECT, related_name="streets"
    )

    class Meta(Directory.Meta):
        verbose_name = "улица"
        verbose_name_plural = "улицы"
        constraints = [
            models.UniqueConstraint(
                "city",
                Lower("name"),
                condition=models.Q(is_deleted=False),
                name="clients_street_unique_name_in_city",
            )
        ]


class ClientType(Directory):
    """Тип клиента: обычный, заводчик, приют…"""

    class Meta(Directory.Meta):
        verbose_name = "тип клиента"
        verbose_name_plural = "типы клиентов"


class ClientSource(Directory):
    """Откуда клиент узнал о клинике («как нашли»)."""

    class Meta(Directory.Meta):
        verbose_name = "источник клиента"
        verbose_name_plural = "источники клиентов («как нашли»)"


# --- Клиент ------------------------------------------------------------------------


class Client(ClinicScopedModel):
    """Клиент (владелец питомцев). Баланс появится вместе со счетами (журнал client_ledger)."""

    class Status(models.TextChoices):
        ACTIVE = "active", "активный"
        TEMPORARY = "temporary", "временный"
        INACTIVE = "inactive", "неактивный"

    # Сквозной номер клиента — по нему клиента называют по телефону и ищут. Выдаётся сам;
    # при переносе из VetManager сохраняется его номер.
    number = models.PositiveIntegerField("№ клиента", unique=True, null=True, editable=False)
    last_name = models.CharField("фамилия", max_length=100)
    first_name = models.CharField("имя", max_length=100, blank=True)
    middle_name = models.CharField("отчество", max_length=100, blank=True)
    passport = models.CharField("паспорт (серия, номер)", max_length=50, blank=True)

    city = models.ForeignKey(
        City, verbose_name="город", on_delete=models.PROTECT, null=True, blank=True
    )
    street = models.ForeignKey(
        Street, verbose_name="улица", on_delete=models.PROTECT, null=True, blank=True
    )
    house = models.CharField("дом, квартира", max_length=100, blank=True)
    zip_code = models.CharField("индекс", max_length=10, blank=True)
    email = models.EmailField("email", blank=True)

    discount_percent = models.DecimalField(
        "скидка, %",
        max_digits=5,
        decimal_places=2,
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    journal_number = models.CharField("номер по журналу", max_length=50, blank=True)
    discount_card = models.CharField("дисконтная карта", max_length=50, blank=True)
    client_type = models.ForeignKey(
        ClientType, verbose_name="тип", on_delete=models.PROTECT, null=True, blank=True
    )
    source = models.ForeignKey(
        ClientSource, verbose_name="как нашли", on_delete=models.PROTECT, null=True, blank=True
    )
    no_mailing = models.BooleanField("отказ от рассылок", default=False)
    in_blacklist = models.BooleanField("в чёрном списке", default=False)
    description = models.TextField("описание", blank=True)
    status = models.CharField(
        "статус", max_length=16, choices=Status.choices, default=Status.ACTIVE, db_index=True
    )
    # Служебный клиент «Гость» — для быстрых счетов без карточки (один на клинику).
    is_guest = models.BooleanField("гость", default=False, editable=False)
    # Фото владельца (снимок с камеры) и согласие на фотографирование и обработку ПДн:
    # без согласия фото не делается (закон о персональных данных).
    photo = models.ForeignKey(
        Attachment,
        verbose_name="фото",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    photo_consent_at = models.DateTimeField(
        "согласие на фото и обработку ПДн", null=True, blank=True
    )

    class Meta:
        verbose_name = "клиент"
        verbose_name_plural = "клиенты"
        ordering = ["last_name", "first_name", "middle_name"]
        indexes = [
            GinIndex(
                fields=["last_name"], name="clients_lastname_trgm", opclasses=["gin_trgm_ops"]
            ),
        ]

    def __str__(self) -> str:
        return self.full_name

    @property
    def full_name(self) -> str:
        return " ".join(p for p in (self.last_name, self.first_name, self.middle_name) if p)


def phone_search_key(number: str) -> str:
    """Ключ для сравнения телефонов: последние 10 цифр.

    «8 (912) 345-67-89», «+7 912 345 67 89» и «9123456789» — один номер.
    Короткие (городские без кода) сравниваются целиком.
    """
    return re.sub(r"\D", "", number)[-10:]


class ClientPhone(models.Model):
    """Телефон клиента. Часть карточки клиента: права и история — как у клиента."""

    class Kind(models.TextChoices):
        MOBILE = "mobile", "мобильный"
        HOME = "home", "домашний"
        WORK = "work", "рабочий"
        OTHER = "other", "другой"

    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="phones")
    kind = models.CharField("тип", max_length=10, choices=Kind.choices, default=Kind.MOBILE)
    number = models.CharField("номер", max_length=30)
    # Последние 10 цифр: «8 (912) 345-67-89» и «+7 912 3456789» — один и тот же номер.
    search_key = models.CharField(max_length=15, db_index=True, editable=False)
    is_primary = models.BooleanField("основной", default=False)
    comment = models.CharField("комментарий", max_length=100, blank=True)

    class Meta:
        default_permissions = ()  # права — как у клиента
        ordering = ["-is_primary", "id"]
        verbose_name = "телефон"
        verbose_name_plural = "телефоны"

    def __str__(self) -> str:
        return self.number

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.search_key = phone_search_key(self.number)
        super().save(*args, **kwargs)


# --- Питомец -----------------------------------------------------------------------


class Pet(ClinicScopedModel):
    """Питомец (пациент). Медкарта привязана к питомцу и уходит с ним к новому владельцу.

    owner — текущий владелец; история владельцев — PetOwnership.
    Возраст не хранится: вычисляется из даты рождения (она может быть приблизительной).
    """

    class Sex(models.TextChoices):
        MALE = "male", "самец"
        FEMALE = "female", "самка"
        UNKNOWN = "unknown", "не указан"

    class Status(models.TextChoices):
        ACTIVE = "active", "активный"
        # Питомец больше не наблюдается (переехал, отдали): в списках не предлагается,
        # но история приёмов и счетов сохраняется.
        INACTIVE = "inactive", "неактивный"
        DEAD = "dead", "умер"

    owner = models.ForeignKey(
        Client, verbose_name="владелец", on_delete=models.PROTECT, related_name="pets"
    )
    name = models.CharField("кличка", max_length=100)
    species = models.ForeignKey(Species, verbose_name="вид", on_delete=models.PROTECT)
    breed = models.ForeignKey(Breed, verbose_name="порода", on_delete=models.PROTECT)
    sex = models.CharField("пол", max_length=10, choices=Sex.choices, default=Sex.UNKNOWN)
    sterilized = models.BooleanField("стерилизован / кастрирован", default=False)
    color = models.ForeignKey(
        Color, verbose_name="окрас", on_delete=models.PROTECT, null=True, blank=True
    )
    birth_date = models.DateField("дата рождения", null=True, blank=True)
    birth_date_approximate = models.BooleanField("дата рождения приблизительная", default=False)
    chip_number = models.CharField("№ чипа", max_length=50, blank=True, db_index=True)
    lab_number = models.CharField("лабораторный №", max_length=50, blank=True)
    notes = models.TextField("примечание", blank=True)
    status = models.CharField(
        "статус", max_length=10, choices=Status.choices, default=Status.ACTIVE, db_index=True
    )
    death_date = models.DateField("дата смерти", null=True, blank=True)

    class Meta:
        verbose_name = "питомец"
        verbose_name_plural = "питомцы"
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class PetOwnership(models.Model):
    """Период владения: кто и когда был владельцем питомца. Текущий — без даты окончания."""

    pet = models.ForeignKey(Pet, on_delete=models.CASCADE, related_name="ownerships")
    client = models.ForeignKey(Client, on_delete=models.PROTECT, related_name="pet_ownerships")
    date_from = models.DateField("с")
    date_to = models.DateField("по", null=True, blank=True)

    class Meta:
        verbose_name = "владение питомцем"
        verbose_name_plural = "история владельцев"
        default_permissions = ()  # часть карточки питомца
        ordering = ["-date_from", "-id"]

    def __str__(self) -> str:
        return f"{self.pet} — {self.client} ({self.date_from}…{self.date_to or ''})"


class PetWeight(models.Model):
    """Вес питомца на дату. Медкарта на этапе 3 тоже будет добавлять сюда вес с приёма."""

    pet = models.ForeignKey(Pet, on_delete=models.CASCADE, related_name="weights")
    date = models.DateField("дата")
    weight = models.DecimalField("вес, кг", max_digits=7, decimal_places=3)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "вес питомца"
        verbose_name_plural = "история веса"
        default_permissions = ()  # часть карточки питомца
        ordering = ["-date", "-created_at"]

    def __str__(self) -> str:
        return f"{self.pet}: {self.weight} кг ({self.date})"


# --- Договор -----------------------------------------------------------------------


class ClientContract(ClinicScopedModel):
    """Договор с клиентом. «Договор заключён» = есть действующий договор.

    Скан договора — файл (core.Attachment) категории «Договор», он необязателен:
    можно отметить, что договор подписан, не загружая скан.
    """

    client = models.ForeignKey(
        Client, verbose_name="клиент", on_delete=models.PROTECT, related_name="contracts"
    )
    number = models.CharField("номер", max_length=50)
    date = models.DateField("дата")
    valid_until = models.DateField("действует до", null=True, blank=True)
    attachment = models.ForeignKey(
        Attachment, verbose_name="скан", on_delete=models.PROTECT, null=True, blank=True
    )
    comment = models.CharField("комментарий", max_length=255, blank=True)

    class Meta:
        verbose_name = "договор"
        verbose_name_plural = "договоры"
        ordering = ["-date", "-created_at"]

    def __str__(self) -> str:
        return f"Договор № {self.number} от {self.date:%d.%m.%Y}"


# --- Баланс клиента ----------------------------------------------------------------


class ClientLedger(LedgerEntry):
    """Журнал расчётов с клиентом: + начисление (выполненный счёт), − оплата.

    Баланс = −(сумма): положительный — аванс (клиент заплатил вперёд),
    отрицательный — долг. Пишут сюда счета и касса — через clients.services.
    """

    amount_fields = ("amount",)

    client = models.ForeignKey(Client, on_delete=models.PROTECT, related_name="ledger")
    amount = MoneyField("сумма (+ начислено, − оплачено)")

    class Meta(LedgerEntry.Meta):
        verbose_name = "расчёт с клиентом"
        verbose_name_plural = "расчёты с клиентами"

    def __str__(self) -> str:
        return f"{self.client}: {self.amount:+}"


class OpeningBalance(Document):
    """Остаток расчётов с клиентом на день перехода: аванс или долг из прежней программы,
    не прошедший через наши счета и кассу (депозит перед операцией, предоплата).

    Выполненный — пишет остаток в журнал расчётов; денег в кассе не двигает.
    """

    doc_type = "opening_balance"

    client = models.ForeignKey(
        Client, verbose_name="клиент", on_delete=models.PROTECT, related_name="+"
    )
    amount = MoneyField("сумма (+ аванс клиента, − долг)")

    class Meta(Document.Meta):
        verbose_name = "остаток расчётов на начало"
        verbose_name_plural = "остатки расчётов на начало"

    def on_execute(self) -> None:
        from clients import services

        services.pay(self.client_id, self.amount, self)  # аванс уменьшает журнал, долг — растит

    def on_rollback(self) -> None:
        from clients import services

        services.reverse_charges(self)


# --- Подпись на планшете -----------------------------------------------------------


class SigningStation(Directory):
    """Планшет для подписи: у каждого — своя учётная запись с единственным правом
    «подписывать на планшете». Документ на подпись отправляют с компьютера."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        verbose_name="учётная запись планшета",
        on_delete=models.PROTECT,
        related_name="signing_station",
    )

    class Meta(Directory.Meta):
        verbose_name = "планшет подписи"
        verbose_name_plural = "планшеты подписи"


class SignatureRequest(BaseModel):
    """Документ, отправленный клиенту на подпись на планшете.

    Текст фиксируется при отправке (html + контрольная сумма): что клиент видел, то и
    подписал, даже если шаблон потом поменяют. Подписанный PDF — в файлах клиента.
    """

    class Purpose(models.TextChoices):
        CONTRACT = "contract", "договор"
        CONSENT = "consent", "согласие на обработку ПДн и фото"
        OTHER = "other", "другой документ"

    class Status(models.TextChoices):
        PENDING = "pending", "ждёт подписи"
        SIGNED = "signed", "подписан"
        CANCELLED = "cancelled", "отменён"

    client = models.ForeignKey(
        Client, verbose_name="клиент", on_delete=models.CASCADE, related_name="+"
    )
    station = models.ForeignKey(
        SigningStation, verbose_name="планшет", on_delete=models.PROTECT, related_name="requests"
    )
    title = models.CharField("документ", max_length=255)
    purpose = models.CharField(
        "назначение", max_length=10, choices=Purpose.choices, default=Purpose.OTHER
    )
    contract = models.ForeignKey(
        ClientContract,
        verbose_name="договор",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    # Документ про одного питомца (эвтаназия, передержка) — какого.
    pet = models.ForeignKey(
        Pet, verbose_name="питомец", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="+",
    )  # fmt: skip
    html = models.TextField("текст документа")
    content_hash = models.CharField("контрольная сумма текста", max_length=64)
    status = models.CharField(
        "статус", max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True
    )
    sent_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="отправил",
        on_delete=models.PROTECT,
        related_name="+",
    )
    expires_at = models.DateTimeField("ждёт до")
    signed_at = models.DateTimeField("подписан", null=True, blank=True)
    signed_from = models.CharField("откуда подписан", max_length=255, blank=True)
    result = models.ForeignKey(
        Attachment,
        verbose_name="подписанный PDF",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    class Meta:
        verbose_name = "документ на подпись"
        verbose_name_plural = "документы на подпись"
        ordering = ["-created_at"]
        permissions = [("sign_on_station", "Подписывать на планшете (учётная запись планшета)")]

    def __str__(self) -> str:
        return f"{self.title} — {self.client}"


class PhotoRequest(BaseModel):
    """Снимок клиента камерой планшета: запрос с компьютера, съёмка — на планшете."""

    class Status(models.TextChoices):
        PENDING = "pending", "ждёт снимка"
        DONE = "done", "снято"
        CANCELLED = "cancelled", "отменено"

    client = models.ForeignKey(
        Client, verbose_name="клиент", on_delete=models.CASCADE, related_name="+"
    )
    station = models.ForeignKey(
        SigningStation,
        verbose_name="планшет",
        on_delete=models.PROTECT,
        related_name="photo_requests",
    )
    status = models.CharField(
        "статус", max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True
    )
    sent_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="кто запросил",
        on_delete=models.PROTECT,
        related_name="+",
    )
    expires_at = models.DateTimeField("ждёт до")
    result = models.ForeignKey(
        Attachment,
        verbose_name="снимок",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    class Meta:
        verbose_name = "снимок на планшете"
        verbose_name_plural = "снимки на планшете"
        ordering = ["-created_at"]
        default_permissions = ()  # права — как на изменение клиента

    def __str__(self) -> str:
        return f"Фото {self.client} — {self.get_status_display()}"
