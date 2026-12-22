from django.apps import AppConfig


class ClientsConfig(AppConfig):
    name = "clients"
    verbose_name = "Клиенты и питомцы"

    def ready(self) -> None:
        from clients import services
        from core.attachments import register_owner
        from core.printing import register_kind

        # К клиентам и питомцам можно прикреплять файлы (договоры, сканы, снимки).
        register_owner("clients.client")
        register_owner("clients.pet")
        register_kind(
            "client_document",
            "Документ клиента (на подпись)",
            variables={
                "client.full_name": "ФИО клиента", "client.phones": "Телефоны",
                "client.address": "Адрес", "client.email": "Email",
                "pets": "Питомцы: name, species, breed",
                "pet.name": "Питомец документа: кличка (при отправке выбирают питомца)",
                "pet.species": "Питомец: вид", "pet.breed": "Питомец: порода",
                "pet.sex": "Питомец: пол (самец / самка, кастрирован)",
                "pet.color": "Питомец: окрас",
                "pet.age": "Питомец: возраст", "pet.birth_date": "Питомец: дата рождения",
                "pet.chip": "Питомец: № чипа",
                "contract.number": "Номер договора", "contract.date": "Дата договора",
            },
            sample=services.sample_client_document_context,
        )  # fmt: skip
