"""Pruebas del Policy Engine: presupuesto mensual, reserva mínima y reparto al 100 % (UC6)."""

from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.policy.engine import PolicyContext, PolicyEngine
from app.schemas.events import NormalizedEvent
from app.schemas.rules import AllocationRule, UserRuleConfig

RULES = UserRuleConfig()  # max 150 USD por operación, presupuesto 1.200 USD, reserva 100 USD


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


def test_sin_contexto_se_comporta_como_antes():
    decision = PolicyEngine.evaluate(make_event(), RULES)
    assert decision.status == "PENDING_APPROVAL"


def test_presupuesto_mensual_bloquea_si_se_pasa():
    ctx = PolicyContext(month_spent_usd=Decimal("1150"), balance_usd=Decimal("5000"))
    decision = PolicyEngine.evaluate(make_event(amount=Decimal("100")), RULES, context=ctx)
    assert decision.status == "BLOCKED_RULE"
    assert "presupuesto mensual" in decision.reason
    assert "50.00 USD disponibles" in decision.reason


def test_presupuesto_mensual_permite_justo_en_el_limite():
    ctx = PolicyContext(month_spent_usd=Decimal("1100"), balance_usd=Decimal("5000"))
    decision = PolicyEngine.evaluate(make_event(amount=Decimal("100")), RULES, context=ctx)
    assert decision.status == "PENDING_APPROVAL"


def test_presupuesto_en_moneda_local_usa_usd():
    # 400.000 COLt a 0,00023 = 92 USD; con 1.150 gastados se pasa de 1.200.
    ctx = PolicyContext(month_spent_usd=Decimal("1150"), balance_usd=Decimal("5000"))
    event = make_event(amount=Decimal("400000"), from_currency="COLt", to_currency="COLt")
    decision = PolicyEngine.evaluate(event, RULES, usd_rate=Decimal("0.00023"), context=ctx)
    assert decision.status == "BLOCKED_RULE"
    assert "COLt" in decision.reason


def test_reserva_minima_bloquea():
    ctx = PolicyContext(month_spent_usd=Decimal("0"), balance_usd=Decimal("180"))
    decision = PolicyEngine.evaluate(make_event(amount=Decimal("100")), RULES, context=ctx)
    assert decision.status == "BLOCKED_RULE"
    assert "reserva mínima" in decision.reason
    assert "80.00 USD" in decision.reason


def test_reserva_minima_permite_si_queda_suficiente():
    ctx = PolicyContext(month_spent_usd=Decimal("0"), balance_usd=Decimal("200"))
    decision = PolicyEngine.evaluate(make_event(amount=Decimal("100")), RULES, context=ctx)
    assert decision.status == "PENDING_APPROVAL"


def test_swap_no_cuenta_como_gasto():
    ctx = PolicyContext(month_spent_usd=Decimal("1200"), balance_usd=Decimal("120"))
    event = make_event(event_type="SWAP", amount=Decimal("100"), to_currency="COLt")
    decision = PolicyEngine.evaluate(event, RULES, context=ctx)
    assert decision.status == "PENDING_APPROVAL"
    assert "SWAP" in decision.reason


def test_limite_por_operacion_tiene_prioridad():
    ctx = PolicyContext(month_spent_usd=Decimal("0"), balance_usd=Decimal("50"))
    decision = PolicyEngine.evaluate(make_event(amount=Decimal("200")), RULES, context=ctx)
    assert decision.status == "BLOCKED_RULE"
    assert "límite máximo por transacción" in decision.reason


def test_reparto_que_no_suma_100_es_invalido():
    with pytest.raises(ValidationError, match="sumar 100"):
        AllocationRule(liquidity_pct=Decimal("50"), savings_pct=Decimal("30"), investment_pct=Decimal("30"))


def test_reparto_desactivado_no_se_valida():
    rule = AllocationRule(enabled=False, liquidity_pct=Decimal("10"), savings_pct=Decimal("10"), investment_pct=Decimal("10"))
    assert rule.enabled is False


def test_reparto_por_defecto_es_valido():
    rule = AllocationRule()
    assert rule.liquidity_pct + rule.savings_pct + rule.investment_pct == Decimal("100")
