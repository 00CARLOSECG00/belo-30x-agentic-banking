"""Professional PDF report generator for individual audit receipts and consolidated user statements."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Iterable

from fpdf import FPDF

from app.mcp_belo.schemas.models import RouteOption
from app.schemas.audit import AuditStepEntry
from app.schemas.auth import UserSessionInfo
from app.schemas.proposals import ProposalResponse

_STAGE_LABELS: dict[str, str] = {
    "EVENT_CAPTURED": "Evento capturado",
    "PROOF_SUBMITTED": "Comprobante adjuntado",
    "LLM_NORMALIZED": "Normalizacion inteligente",
    "ROUTE_OPTIMIZED": "Ruta optimizada",
    "RULE_EVALUATED": "Reglas evaluadas",
    "NOTIFIED": "Notificacion enviada",
    "HUMAN_ROUTE_OVERRIDE": "Cambio manual de ruta",
    "HUMAN_DECISION": "Decision humana",
    "MCP_EXECUTED": "Ejecucion en Belo MCP",
    "ESCALATED_TO_SUPPORT": "Escalado a Soporte Belo",
}

_STATUS_LABELS: dict[str, str] = {
    "EXECUTED": "Ejecutada",
    "AUTO_APPROVED": "Auto-aprobada",
    "HUMAN_APPROVED": "Aprobada",
    "PENDING_APPROVAL": "Pendiente de aprobacion",
    "SUSPICIOUS_HOLD": "Retenida por seguridad",
    "BLOCKED_RULE": "Bloqueada por regla",
    "REJECTED": "Rechazada",
    "FAILED": "Fallida",
}

_EVENT_LABELS: dict[str, str] = {
    "PAYMENT": "Pago",
    "INCOME_RECEIVED": "Ingreso",
    "INVESTMENT": "Inversion",
    "SAVING": "Ahorro",
    "SWAP": "Conversion",
    "BRIDGE": "Puente",
}


def _safe(value: object) -> str:
    """Normalize text for built-in Helvetica (latin-1) so Spanish accents render cleanly."""
    text = str(value if value is not None else "")
    replacements = {
        "\u2014": " - ",
        "\u2013": "-",
        "\u2192": "->",
        "\u2022": "-",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2264": "<=",
        "\u2265": ">=",
        "\u2248": "~",
        "\u2026": "...",
        "\u00a0": " ",
    }
    for src, dst in replacements.items():
        text = text.replace(src, dst)
    return text.encode("latin-1", "replace").decode("latin-1")


def _fmt_dt(dt: datetime | None) -> str:
    if dt is None:
        return "-"
    return dt.strftime("%Y-%m-%d %H:%M:%S UTC")


def _route_protocol(route: RouteOption | None) -> str:
    if route is None:
        return "Belo Direct"
    protocols = [s.protocol for s in route.steps if s.protocol]
    return " + ".join(protocols) if protocols else route.route_id


def _estimate_route_savings_usd(proposal: ProposalResponse) -> tuple[Decimal, Decimal]:
    """Return (saved_pct, saved_usd) comparing selected_route vs 2nd best candidate route."""
    selected = proposal.selected_route
    if selected is None:
        return Decimal("0.00"), Decimal("0.00")

    candidates = list(proposal.candidate_routes or [])
    if not candidates:
        candidates = [selected] + list(proposal.alternative_routes or [])

    others = [r for r in candidates if r.route_id != selected.route_id]
    if not others:
        return Decimal("0.00"), Decimal("0.00")

    runner_up = min(others, key=lambda r: r.total_cost_pct)
    saved_pct = max(Decimal("0.00"), runner_up.total_cost_pct - selected.total_cost_pct)

    fee_diff = max(Decimal("0.00"), runner_up.estimated_fee_usd - selected.estimated_fee_usd)
    notional = Decimal(str(proposal.normalized_event.amount or "0"))
    pct_usd = (notional * saved_pct / Decimal("100")).quantize(Decimal("0.01"))
    saved_usd = max(fee_diff, pct_usd).quantize(Decimal("0.01"))
    return saved_pct.quantize(Decimal("0.01")), saved_usd


class _BeloPDF(FPDF):
    """Styled FPDF document with Belo header and footer."""

    def __init__(self, doc_title: str) -> None:
        super().__init__(orientation="P", unit="mm", format="A4")
        self.doc_title = _safe(doc_title)
        self.set_auto_page_break(auto=True, margin=16)

    def header(self) -> None:
        self.set_fill_color(20, 20, 30)
        self.rect(0, 0, 210, 24, "F")
        self.set_text_color(162, 140, 255)
        self.set_font("Helvetica", "B", 13)
        self.set_xy(12, 6)
        self.cell(0, 6, "belo.", new_x="LMARGIN", new_y="NEXT")
        self.set_text_color(255, 255, 255)
        self.set_font("Helvetica", "B", 11)
        self.set_xy(12, 13)
        self.cell(0, 6, self.doc_title, new_x="LMARGIN", new_y="NEXT")
        self.set_y(29)

    def footer(self) -> None:
        self.set_y(-12)
        self.set_font("Helvetica", "", 8)
        self.set_text_color(120, 120, 135)
        self.cell(
            0,
            6,
            _safe(f"Belo 30x Agentic Banking | Documento verificable | Pagina {self.page_no()}"),
            align="C",
        )

    def section_title(self, title: str) -> None:
        self.ln(2)
        self.set_font("Helvetica", "B", 10)
        self.set_text_color(88, 53, 232)
        self.cell(0, 6, _safe(title.upper()), new_x="LMARGIN", new_y="NEXT")
        self.set_draw_color(220, 215, 245)
        self.line(12, self.get_y(), 198, self.get_y())
        self.ln(2)
        self.set_text_color(30, 30, 40)

    def kv_row(self, label: str, value: str) -> None:
        self.set_font("Helvetica", "B", 9)
        self.set_text_color(90, 90, 105)
        self.cell(48, 5.5, _safe(label), border=0)
        self.set_font("Helvetica", "", 9)
        self.set_text_color(25, 25, 35)
        self.multi_cell(0, 5.5, _safe(value), new_x="LMARGIN", new_y="NEXT")


def generate_proposal_audit_pdf(
    proposal: ProposalResponse,
    user: UserSessionInfo,
    audit_logs: Iterable[AuditStepEntry],
) -> bytes:
    """Generate an individual audit receipt PDF for a single proposal."""
    pdf = _BeloPDF("Belo Agentic Banking - Comprobante de Auditoria")
    pdf.set_margins(12, 29, 12)
    pdf.add_page()

    ev = proposal.normalized_event
    status_label = _STATUS_LABELS.get(proposal.status, proposal.status)
    event_label = _EVENT_LABELS.get(ev.event_type, ev.event_type)

    # 1. General data
    pdf.section_title("Resumen de la operacion")
    pdf.kv_row("Usuario ($belotag):", f"{user.belotag} ({user.full_name or user.email or 'Cuenta personal'})")
    pdf.kv_row("ID de propuesta:", proposal.id)
    pdf.kv_row("Fecha de creacion:", _fmt_dt(proposal.created_at))
    pdf.kv_row("Estado final:", status_label)
    if proposal.approval_mode:
        pdf.kv_row("Modo de aprobacion:", proposal.approval_mode)
    pdf.kv_row("Operacion / Destino:", f"{event_label} - {ev.merchant_or_target}")
    pdf.kv_row("Monto y moneda:", f"{ev.amount} {ev.from_currency} -> {ev.to_currency}")
    pdf.kv_row("Redes:", f"{ev.from_chain} -> {ev.to_chain}")

    # 2. Selected route + savings
    pdf.section_title("Ruta seleccionada y optimizacion")
    route = proposal.selected_route
    saved_pct, saved_usd = _estimate_route_savings_usd(proposal)
    if route is not None:
        pdf.kv_row("Protocolo / Ruta:", f"{_route_protocol(route)} ({route.route_id})")
        pdf.kv_row("Red de ejecucion:", route.network or ev.from_chain)
        pdf.kv_row(
            "Comision estimada:",
            f"${route.estimated_fee_usd} USD ({route.total_cost_pct}% costo total)",
        )
        pdf.kv_row("Tiempo estimado:", route.estimated_time_label or "~5 seg")
        pdf.kv_row(
            "Monto neto estimado:",
            f"{route.estimated_output} {route.output_token or ev.to_currency}",
        )
        pdf.kv_row(
            "Ahorro frente a 2a opcion:",
            f"${saved_usd} USD ({saved_pct}%)" if saved_usd > 0 or saved_pct > 0 else "Ruta base optima",
        )
    else:
        pdf.kv_row("Ruta:", "Transferencia directa Belo")

    # 3. Explanation & policy
    pdf.section_title("Explicacion del agente y evaluacion deterministica")
    pdf.set_font("Helvetica", "", 9)
    pdf.set_text_color(30, 30, 40)
    pdf.multi_cell(0, 5.2, _safe(proposal.human_explanation), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(1.5)
    pdf.set_font("Helvetica", "I", 8.5)
    pdf.set_text_color(85, 85, 100)
    pdf.multi_cell(
        0,
        5.0,
        _safe(f"Regla aplicada: {proposal.rule_evaluation_reason}"),
        new_x="LMARGIN",
        new_y="NEXT",
    )

    # 4. Execution signature / receipt if available
    if proposal.approval_signature or (proposal.execution_receipt and proposal.execution_receipt.tx_hashes):
        pdf.section_title("Evidencia criptografica de ejecucion")
        if proposal.approval_signature:
            pdf.kv_row("Firma de aprobacion:", proposal.approval_signature)
        if proposal.execution_receipt and proposal.execution_receipt.tx_hashes:
            pdf.kv_row("Tx hashes:", ", ".join(proposal.execution_receipt.tx_hashes))
            pdf.kv_row("Ejecutado en:", _fmt_dt(proposal.execution_receipt.timestamp))

    # 5. Audit timeline
    pdf.section_title("Linea de tiempo de auditoria (audit_logs)")
    logs_list = list(audit_logs)
    if not logs_list:
        pdf.set_font("Helvetica", "", 9)
        pdf.cell(0, 6, "Sin eventos de auditoria registrados.", new_x="LMARGIN", new_y="NEXT")
    else:
        for entry in logs_list:
            stage_text = _STAGE_LABELS.get(entry.stage, entry.stage)
            pdf.set_fill_color(245, 244, 252)
            pdf.set_font("Helvetica", "B", 8.5)
            pdf.set_text_color(45, 35, 90)
            pdf.cell(
                0,
                5.5,
                _safe(f"Paso {entry.step_order} | {stage_text} ({entry.actor}) - {_fmt_dt(entry.created_at)}"),
                fill=True,
                new_x="LMARGIN",
                new_y="NEXT",
            )
            pdf.set_font("Helvetica", "", 8.5)
            pdf.set_text_color(40, 40, 50)
            pdf.multi_cell(0, 4.8, _safe(entry.summary), new_x="LMARGIN", new_y="NEXT")
            pdf.ln(1.5)

    return bytes(pdf.output())


def generate_user_summary_pdf(
    user: UserSessionInfo,
    proposals: Iterable[ProposalResponse],
) -> bytes:
    """Generate a consolidated user statement PDF with KPIs and transaction table."""
    pdf = _BeloPDF("Belo Agentic Banking - Estado de Cuenta Consolidado")
    pdf.set_margins(12, 29, 12)
    pdf.add_page()

    items = list(proposals)
    total_ops = len(items)
    executed_items = [p for p in items if p.status == "EXECUTED"]
    total_executed_usd = sum(
        (Decimal(str(p.normalized_event.amount)) for p in executed_items),
        Decimal("0.00"),
    )
    auto_approved = sum(
        1 for p in items if p.approval_mode == "AUTO_RULE" or p.status == "AUTO_APPROVED"
    )
    blocked_or_pending = sum(
        1
        for p in items
        if p.status in {"PENDING_APPROVAL", "SUSPICIOUS_HOLD", "BLOCKED_RULE", "REJECTED"}
    )
    total_savings_usd = sum(
        (_estimate_route_savings_usd(p)[1] for p in items),
        Decimal("0.00"),
    )

    # Header info
    pdf.set_font("Helvetica", "B", 10)
    pdf.set_text_color(30, 30, 40)
    pdf.cell(
        0,
        6,
        _safe(f"Titular: {user.belotag} ({user.full_name or user.email or 'Cuenta personal'})"),
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.set_font("Helvetica", "", 8.5)
    pdf.set_text_color(100, 100, 115)
    pdf.cell(
        0,
        5,
        _safe(f"Fecha de emision: {_fmt_dt(datetime.now(timezone.utc))}"),
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.ln(3)

    # KPI boxes (4 across)
    pdf.section_title("Indicadores clave (KPIs)")
    kpis = [
        ("Total operaciones", str(total_ops)),
        ("Monto ejecutado", f"${total_executed_usd:.2f} USD"),
        ("Auto vs Bloq/Pend", f"{auto_approved} / {blocked_or_pending}"),
        ("Ahorro comisiones", f"${total_savings_usd:.2f} USD"),
    ]
    box_w = 44.5
    gap = 2.0
    start_x = 12.0
    top_y = pdf.get_y()
    for idx, (label, val) in enumerate(kpis):
        x = start_x + idx * (box_w + gap)
        pdf.set_fill_color(245, 244, 252)
        pdf.set_draw_color(215, 210, 240)
        pdf.rect(x, top_y, box_w, 16, "FD")
        pdf.set_xy(x + 2, top_y + 2)
        pdf.set_font("Helvetica", "", 7.5)
        pdf.set_text_color(100, 95, 125)
        pdf.cell(box_w - 4, 4, _safe(label))
        pdf.set_xy(x + 2, top_y + 7.5)
        pdf.set_font("Helvetica", "B", 10.5)
        pdf.set_text_color(35, 30, 65)
        pdf.cell(box_w - 4, 6, _safe(val))
    pdf.set_y(top_y + 20)

    # Transactions table
    pdf.section_title("Historial consolidado de operaciones")
    if not items:
        pdf.set_font("Helvetica", "", 9)
        pdf.cell(0, 6, "No existen operaciones registradas para este usuario.", new_x="LMARGIN", new_y="NEXT")
    else:
        col_widths = [25, 44, 28, 42, 22, 25]
        headers = ["Fecha", "Operacion / Destino", "Monto", "Ruta / Red", "Comision", "Estado"]
        pdf.set_fill_color(30, 28, 48)
        pdf.set_text_color(255, 255, 255)
        pdf.set_font("Helvetica", "B", 8)
        for w, h in zip(col_widths, headers):
            pdf.cell(w, 6.5, _safe(h), border=1, fill=True)
        pdf.ln()

        pdf.set_font("Helvetica", "", 7.5)
        for idx, p in enumerate(items):
            ev = p.normalized_event
            route = p.selected_route
            fill = idx % 2 == 1
            pdf.set_fill_color(248, 248, 252)
            pdf.set_text_color(30, 30, 40)

            date_str = p.created_at.strftime("%Y-%m-%d %H:%M") if p.created_at else "-"
            op_str = f"{_EVENT_LABELS.get(ev.event_type, ev.event_type)}: {ev.merchant_or_target}"[:28]
            amt_str = f"{ev.amount} {ev.from_currency}"[:18]
            route_str = f"{_route_protocol(route)} ({route.network if route else ev.from_chain})"[:27]
            fee_str = f"${route.estimated_fee_usd}" if route else "$0.00"
            st_str = _STATUS_LABELS.get(p.status, p.status)[:16]

            row_vals = [date_str, op_str, amt_str, route_str, fee_str, st_str]
            for w, val in zip(col_widths, row_vals):
                pdf.cell(w, 6, _safe(val), border=1, fill=fill)
            pdf.ln()

    return bytes(pdf.output())
