"""API пересмотра цен (ADR-030). Всё — только с особым правом inventory.manage_prices."""

from collections.abc import Callable
from typing import Any
from uuid import UUID

from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from catalog.services import CatalogError
from core.api.permissions import require_special
from inventory import pricing

RIGHT = "inventory.manage_prices"


def _strings(value: Any) -> Any:
    """Деньги и количества — строкой, как во всём API."""
    if isinstance(value, dict):
        return {k: _strings(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_strings(v) for v in value]
    return str(value) if isinstance(value, pricing.Decimal) else value


def _checked(action: Callable[[], Any]) -> Any:
    try:
        return action()
    except (pricing.PricingError, CatalogError) as error:
        raise ValidationError({"detail": str(error)}) from error


class PricingAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def initial(self, request: Request, *args: Any, **kwargs: Any) -> None:
        super().initial(request, *args, **kwargs)
        require_special(request, RIGHT)


class PricingView(PricingAPIView):
    """GET — все товары; ?document=<id прихода> — только товары этой накладной."""

    def get(self, request: Request) -> Response:
        document = request.query_params.get("document")
        if document:
            try:
                document = str(UUID(document))
            except ValueError as error:
                raise ValidationError({"detail": "Накладная не найдена."}) from error
        return Response(_strings(pricing.review(document or None)))


class PricingReceiptsView(PricingAPIView):
    def get(self, request: Request) -> Response:
        return Response(pricing.receipts())


class PricingCalculateView(PricingAPIView):
    """POST {item, pack_cost} — цены от закупки; {item, pack_price} — цены частей упаковки."""

    def post(self, request: Request) -> Response:
        item, data = request.data.get("item"), request.data
        if "pack_price" in data:
            return Response(
                _strings(_checked(lambda: pricing.split_price(item, data["pack_price"])))
            )
        return Response(_strings(_checked(lambda: pricing.calculate(item, data.get("pack_cost")))))


class PricingApplyView(PricingAPIView):
    def post(self, request: Request) -> Response:
        rows = request.data.get("rows")
        if not isinstance(rows, list) or not rows:
            raise ValidationError({"detail": "Ничего не выбрано."})
        return Response({"changed": _checked(lambda: pricing.apply(rows))})


class PricingSettingsView(PricingAPIView):
    def _data(self, rules: Any) -> Response:
        fields = (
            "tiers", "min_prices", "part_percent", "rounding", "threshold_percent", "remind_days",
        )  # fmt: skip
        return Response(_strings({f: getattr(rules, f) for f in fields}))

    def get(self, request: Request) -> Response:
        return self._data(pricing.get_settings())

    def put(self, request: Request) -> Response:
        return self._data(_checked(lambda: pricing.save_settings(request.data)))


class PricingAlertView(PricingAPIView):
    """Значок в шапке: GET — сколько товаров ждут; POST — «Напомнить позже»."""

    def get(self, request: Request) -> Response:
        return Response(pricing.alert(request.user))

    def post(self, request: Request) -> Response:
        pricing.snooze(request.user)
        return Response(pricing.alert(request.user))
