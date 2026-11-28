"""Pruebas del Policy Engine con conversión a USD (UC6)."""

from decimal import Decimal

import pytest

from app.policy.engine import PolicyEngine
from app.policy.fx import get_usd_rate
from app.schemas.events import NormalizedEvent
from app.schemas.rules import UserRuleConfig

COLT_USD = Decimal("0.00023")  # ~4.350 COP por USD
ARGT_USD = Decimal("0.00083")  # ~1.200 ARS por USD


def make_event(**overrides) -> NormalizedEvent:
    data = dict(
        source="USER_PROMPT",
        event_type="PAYMENT",
        amount=Decimal("100"),
        from_currency="USDT",
        to_currency="USDT",
        merchant_or_target="BelotagTrusted",
        category="TRANSFER",
    )
    data.update(overrides)
    return NormalizedEvent(**data)


RULES = UserRuleConfig()  # max_single_tx_usd = 150


def test_moneda_local_pequena_no_se_bloquea():
    # 1.000 COLt ≈ 0,23 USD: antes se bloqueaba por "superar 150 USD".
    event = make_event(amount=Decimal("1000"), from_currency="COLt", to_currency="COLt")
    decision = PolicyEngine.evaluate(event, RULES, usd_rate=COLT_USD)
    assert decision.status == "PENDING_APPROVAL"
    assert decision.amount_usd == Decimal("0.23")


def test_moneda_local_grande_si_se_bloquea():
    # 200.000 ARGt ≈ 166 USD > 150 USD
    event = make_event(amount=Decimal("200000"), from_currency="ARGt", to_currency="ARGt")
    decision = PolicyEngine.evaluate(event, RULES, usd_rate=ARGT_USD)
    assert decision.status == "BLOCKED_RULE"
    assert "≈ 166.00 USD" in decision.reason


def test_stablecoin_usa_tasa_uno_sin_precio():
    decision = PolicyEngine.evaluate(make_event(amount=Decimal("160")), RULES)
    assert decision.status == "BLOCKED_RULE"
    assert decision.amount_usd == Decimal("160.00")


def test_sin_precio_pide_aprobacion_humana():
    event = make_event(amount=Decimal("1000"), from_currency="COLt", to_currency="COLt")
    decision = PolicyEngine.evaluate(event, RULES, usd_rate=None)
    assert decision.status == "PENDING_APPROVAL"
    assert "No pude obtener el precio" in decision.reason
    assert decision.amount_usd is None


def test_anomalia_por_monto_usa_usd():
    # 3x150 = 450 USD de umbral. 2.000.000 COLt ≈ 460 USD -> retención
    event = make_event(amount=Decimal("2000000"), from_currency="COLt", to_currency="COLt")
    decision = PolicyEngine.evaluate(event, RULES, usd_rate=COLT_USD)
    assert decision.status == "SUSPICIOUS_HOLD"


def test_recurrente_auto_aprobado_en_moneda_local():
    # 40.000 COLt ≈ 9,20 USD <= 50 USD, comercio confiable
    event = make_event(
        amount=Decimal("40000"), from_currency="COLt", to_currency="COLt",
        merchant_or_target="Spotify", is_recurring=True, category="SUBSCRIPTION",
    )
    decision = PolicyEngine.evaluate(event, RULES, usd_rate=COLT_USD)
    assert decision.status == "AUTO_APPROVED"


def test_ingreso_no_depende_del_precio():
    event = make_event(
        event_type="INCOME_RECEIVED", amount=Decimal("500000"),
        from_currency="COLt", to_currency="COLt", category="INCOME",
    )
    decision = PolicyEngine.evaluate(event, RULES, usd_rate=None)
    assert decision.status == "PENDING_APPROVAL"
    assert decision.allocation_breakdown is not None


class _FakeQuote:
    def __init__(self, mid):
        self.mid = mid


class _FakeClient:
    def __init__(self, mid=None, fail=False):
        self.mid, self.fail, self.pairs = mid, fail, []

    async def get_price(self, pair):
        self.pairs.append(pair)
        if self.fail:
            raise RuntimeError("API caída")
        return _FakeQuote(self.mid)


@pytest.mark.asyncio
async def test_get_usd_rate_stablecoin_no_consulta_api():
    client = _FakeClient(fail=True)
    assert await get_usd_rate("USDC", client=client) == Decimal("1")
    assert client.pairs == []


@pytest.mark.asyncio
async def test_get_usd_rate_moneda_local():
    client = _FakeClient(mid=Decimal("0.00023"))
    assert await get_usd_rate("COLt", client=client) == Decimal("0.00023")
    assert client.pairs == ["COLt/USDT"]


@pytest.mark.asyncio
async def test_get_usd_rate_falla_devuelve_none():
    assert await get_usd_rate("COLt", client=_FakeClient(fail=True)) is None
