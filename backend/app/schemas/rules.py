from decimal import Decimal
from typing import Literal
from pydantic import BaseModel, Field, model_validator


class AllocationRule(BaseModel):
    """Distribución automática cuando entra dinero (ej. pago freelance o salario)."""
    enabled: bool = True
    liquidity_pct: Decimal = Field(default=Decimal("50"), ge=0, le=100)  # Disponible para gastos
    savings_pct: Decimal = Field(default=Decimal("30"), ge=0, le=100)    # Ahorro en stablecoins
    investment_pct: Decimal = Field(default=Decimal("20"), ge=0, le=100) # Vaults Morpho / rendimiento

    @model_validator(mode="after")
    def _check_total_is_100(self) -> "AllocationRule":
        """Si la distribución está activa, los porcentajes deben sumar exactamente 100 %."""
        total = self.liquidity_pct + self.savings_pct + self.investment_pct
        if self.enabled and total != Decimal("100"):
            raise ValueError(
                f"La distribución de ingresos debe sumar 100 % (liquidez {self.liquidity_pct} + "
                f"ahorro {self.savings_pct} + inversión {self.investment_pct} = {total} %)."
            )
        return self


class UserRuleConfig(BaseModel):
    # Límites financieros duros (en equivalente USD/USDT)
    max_single_tx_usd: Decimal = Field(default=Decimal("150.00"), gt=0)
    monthly_budget_usd: Decimal = Field(default=Decimal("1200.00"), gt=0)
    min_reserve_balance_usd: Decimal = Field(default=Decimal("100.00"), ge=0)

    # Reglas de autonomía
    auto_approve_recurring_under_usd: Decimal = Field(default=Decimal("50.00"), ge=0)
    require_approval_for_swaps: bool = True
    require_approval_for_investments: bool = True
    require_approval_for_bridges: bool = True

    # Listas blancas / negras
    allowed_merchants: list[str] = Field(default_factory=lambda: ["AWS", "Netflix", "Spotify", "BelotagTrusted"])
    allowed_chains: list[str] = Field(default_factory=lambda: ["arbitrum", "base", "polygon"])

    # Distribución de ingresos
    income_allocation: AllocationRule = Field(default_factory=AllocationRule)

    # Notificaciones y seguridad
    notify_on_blocked: bool = True
    notify_on_pending_approval: bool = True
    notification_channel: Literal["EMAIL_MAGIC_LINK", "WEB_AND_MOBILE_LINK", "WEB_ONLY"] = "EMAIL_MAGIC_LINK"
    anomaly_threshold_multiplier: Decimal = Field(default=Decimal("3.0"), gt=1)  # Bloquea si supera 3x el promedio