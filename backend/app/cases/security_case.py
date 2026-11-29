"""UC11: agentic verification of held operations via OCR.space / pypdf + Groq LLM + auto-escalation.

Extracts plain text from uploaded receipts (PDF via pypdf, images via OCR.space HTTP API),
evaluates the extracted text with the configured Groq model, and either releases the hold
or automatically escalates to Belo Support (UC12).
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import re
import unicodedata
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Iterable, Literal, Optional

import httpx
from pydantic import BaseModel

from app.agents import anomaly_detector
from app.agents.event_normalizer import GROQ_CHAT_URL, strip_think_blocks
from app.core.config import settings
from app.schemas.audit import AuditStepEntry
from app.schemas.proposals import ProposalResponse
from app.schemas.support import SupportTicket

logger = logging.getLogger(__name__)

PROOF_SUBMITTED = "PROOF_SUBMITTED"
# Stage and metadata written by UC12 when it opens a support ticket.
SUPPORT_STAGE = "ESCALATED_TO_SUPPORT"
SUPPORT_KEY = "support_ticket"

MAX_PROOF_BYTES = 4 * 1024 * 1024
MAX_PROOF_ATTEMPTS = 5

_DEFAULT_PROOFS_DIR = Path(__file__).resolve().parents[2] / "var" / "proofs"
_AMOUNT_TOLERANCE_PCT = Decimal("0.02")
_OCR_SPACE_URL = "https://api.ocr.space/parse/image"

_PROOF_SYSTEM_PROMPT = """Eres un agente de verificación documental financiera para Belo.
Recibirás texto extraído por OCR o PDF de un archivo adjuntado por el usuario como comprobante o factura.
Analiza el texto y devuelve ÚNICAMENTE un objeto JSON estricto con exactamente estas claves:
{
  "is_valid_receipt": boolean,
  "detected_amount": number | null,
  "detected_currency": string | null,
  "detected_merchant": string | null,
  "reasoning": string
}
Reglas:
- is_valid_receipt debe ser true solo si el texto corresponde a una factura, recibo o comprobante de pago legítimo con información suficiente.
- detected_amount debe ser el monto total numérico (sin símbolos ni separadores de miles ambiguos), o null si no se identifica.
- detected_currency debe ser el código o símbolo de moneda detectado (ej. "USD", "ARS", "USDT"), o null.
- detected_merchant debe ser el nombre del comercio, emisor o destinatario del pago, o null.
- reasoning debe ser una explicación breve y clara en español."""


class ProofAgentAnalysis(BaseModel):
    is_valid_receipt: bool
    detected_amount: Optional[float] = None
    detected_currency: Optional[str] = None
    detected_merchant: Optional[str] = None
    reasoning: str


class ProofCheck(BaseModel):
    id: Literal["receipt", "amount", "payee", "unused_file", "risk"]
    label: str
    passed: bool
    detail: str


class ProofRecord(BaseModel):
    sha256: str
    file_type: str
    size_bytes: int
    declared_amount: Optional[str] = None
    declared_payee: Optional[str] = None
    detected_amount: Optional[float] = None
    detected_currency: Optional[str] = None
    detected_merchant: Optional[str] = None
    reasoning: Optional[str] = None
    passed: bool
    checks: list[ProofCheck]
    submitted_at: Optional[datetime] = None


class SecurityCase(BaseModel):
    proposal_id: str
    held: bool
    risk: Literal["HIGH", "REVIEW"]
    proof: Optional[ProofRecord] = None
    attempts_left: int
    ticket_id: Optional[str] = None
    ticket_status: Optional[str] = None
    ticket: Optional[SupportTicket] = None
    can_submit_proof: bool
    can_approve: bool
    next_step: str


def risk_level(proposal: ProposalResponse) -> Literal["HIGH", "REVIEW"]:
    """HIGH for destinations flagged as malicious: a document alone cannot release them."""
    target = proposal.normalized_event.merchant_or_target.strip().lower()
    flagged = any(word in target for word in anomaly_detector._HIGH_RISK_KEYWORDS)
    return "HIGH" if flagged else "REVIEW"


def detect_file_type(data: bytes) -> Optional[str]:
    """Identify the file by its content; the name and declared type are not trusted."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith(b"%PDF-"):
        return "pdf"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def extract_text_from_proof(raw_bytes: bytes, ext: str) -> str:
    """Extract plain text from a PDF using pypdf without OS binaries."""
    normalized_ext = ext.lower().strip()
    if normalized_ext == "pdf":
        try:
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(raw_bytes))
            pages = [(page.extract_text() or "").strip() for page in reader.pages]
            return "\n".join(p for p in pages if p).strip()
        except Exception as exc:
            logger.warning("PDF text extraction failed: %s", exc)
            return ""
    return ""


async def _extract_text_via_ocr_space(raw_bytes: bytes, ext: str) -> str:
    """Extract plain text from an image via OCR.space (spa -> eng fallback on error/rate-limit/empty)."""
    normalized_ext = ext.lower().strip()
    mime = "jpeg" if normalized_ext == "jpg" else normalized_ext
    b64 = base64.b64encode(raw_bytes).decode("ascii")
    base64_image = f"data:image/{mime};base64,{b64}"

    attempts = (
        ("spa", "2"),
        ("eng", "2"),
        ("eng", "1"),
    )

    async with httpx.AsyncClient(timeout=20.0) as client:
        for language, engine in attempts:
            try:
                response = await client.post(
                    _OCR_SPACE_URL,
                    headers={"apikey": settings.OCR_SPACE_API_KEY},
                    data={
                        "base64Image": base64_image,
                        "language": language,
                        "isOverlayRequired": "false",
                        "OCREngine": engine,
                    },
                )
                try:
                    response.raise_for_status()
                except httpx.HTTPStatusError as exc:
                    logger.warning(
                        "OCR.space HTTP %s (language=%s, OCREngine=%s): %s",
                        exc.response.status_code,
                        language,
                        engine,
                        exc.response.text[:500],
                    )
                    continue

                result = response.json()
                is_errored = bool(result.get("IsErroredOnProcessing"))
                parsed_results = result.get("ParsedResults") or []
                parsed_text = ""
                if isinstance(parsed_results, list) and parsed_results:
                    parsed_text = str(parsed_results[0].get("ParsedText") or "").strip()

                if not is_errored and parsed_text:
                    return parsed_text

                logger.warning(
                    "OCR.space empty or error (language=%s, OCREngine=%s, IsErroredOnProcessing=%s, OCRExitCode=%s, ErrorMessage=%s, ErrorDetails=%s)",
                    language,
                    engine,
                    is_errored,
                    result.get("OCRExitCode"),
                    result.get("ErrorMessage"),
                    result.get("ErrorDetails"),
                )
            except Exception as exc:
                logger.warning(
                    "OCR.space exception (language=%s, OCREngine=%s): %s",
                    language,
                    engine,
                    exc,
                )

    return ""


async def _call_groq_json(payload: dict, label: str) -> ProofAgentAnalysis:
    api_key = (settings.GROQ_API_KEY or "").strip()
    async with httpx.AsyncClient(timeout=20.0) as client:
        response = await client.post(
            GROQ_CHAT_URL,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json=payload,
        )
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            logger.warning(
                "Groq %s HTTP %s: %s",
                label,
                exc.response.status_code,
                exc.response.text[:500],
            )
            raise
        body = response.json()
        raw_content = body["choices"][0]["message"]["content"]
        parsed = json.loads(strip_think_blocks(raw_content))
        if not isinstance(parsed, dict):
            raise ValueError("La respuesta del agente no es un objeto JSON.")
        return ProofAgentAnalysis.model_validate(parsed)


async def analyze_proof_with_agent(
    extracted_text: str, proposal: ProposalResponse
) -> ProofAgentAnalysis:
    """Evaluate OCR/PDF text with Groq LLM (settings.GROQ_MODEL) and return strict analysis."""
    if not extracted_text.strip():
        logger.warning("Proof text for proposal %s is empty or unreadable.", proposal.id)
        return ProofAgentAnalysis(
            is_valid_receipt=False,
            reasoning="El texto extraído del comprobante está vacío o es ilegible.",
        )

    api_key = (settings.GROQ_API_KEY or "").strip()
    if not api_key:
        logger.warning("GROQ_API_KEY not configured; cannot analyze proof for %s.", proposal.id)
        return ProofAgentAnalysis(
            is_valid_receipt=False,
            reasoning="No se pudo analizar el comprobante porque GROQ_API_KEY no está configurada.",
        )

    event = proposal.normalized_event
    user_prompt = (
        f"Operación retenida de referencia: monto={event.amount} {event.from_currency}, "
        f"comercio/destino='{event.merchant_or_target}'.\n\n"
        f"Texto extraído del comprobante:\n{extracted_text[:6000]}"
    )

    payload = {
        "model": settings.GROQ_MODEL,
        "temperature": 0.1,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": _PROOF_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
    }

    try:
        return await _call_groq_json(payload, f"text({settings.GROQ_MODEL})")
    except Exception as exc:
        logger.warning("Groq proof text analysis failed for %s: %s", proposal.id, exc)
        return ProofAgentAnalysis(
            is_valid_receipt=False,
            reasoning=f"No se pudo completar el análisis agéntico del comprobante ({exc}).",
        )


async def analyze_proof_file_with_agent(
    raw_bytes: bytes, file_type: str, proposal: ProposalResponse
) -> ProofAgentAnalysis:
    """Extract text (pypdf for PDF, OCR.space for images) and evaluate with settings.GROQ_MODEL."""
    normalized_ext = file_type.lower().strip()
    if normalized_ext == "pdf":
        extracted_text = extract_text_from_proof(raw_bytes, "pdf")
    else:
        extracted_text = await _extract_text_via_ocr_space(raw_bytes, normalized_ext)
    return await analyze_proof_with_agent(extracted_text, proposal)


def _plain_name(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value)
    without_accents = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r"[\W_]+", "", without_accents.casefold())


def _amount_matches(detected_amount: Optional[float], expected: Decimal) -> bool:
    if detected_amount is None:
        return False
    try:
        detected = Decimal(str(detected_amount))
    except (InvalidOperation, ValueError):
        return False
    tolerance = abs(expected) * _AMOUNT_TOLERANCE_PCT
    return abs(detected - expected) <= tolerance


def _merchant_matches(detected_merchant: Optional[str], expected_target: str) -> bool:
    if not detected_merchant:
        return False
    wanted = _plain_name(expected_target)
    got = _plain_name(detected_merchant)
    if not wanted or not got:
        return False
    return wanted in got or got in wanted


def check_proof(
    proposal: ProposalResponse,
    data: bytes,
    file_type: str,
    analysis: ProofAgentAnalysis,
    used_elsewhere: set[str],
) -> ProofRecord:
    event = proposal.normalized_event
    digest = hashlib.sha256(data).hexdigest()
    unused = digest not in used_elsewhere
    risk = risk_level(proposal)
    amount_ok = _amount_matches(analysis.detected_amount, event.amount)
    merchant_ok = _merchant_matches(analysis.detected_merchant, event.merchant_or_target)
    risk_ok = risk != "HIGH"

    detected_amount_str = (
        f"{analysis.detected_amount} {analysis.detected_currency or ''}".strip()
        if analysis.detected_amount is not None
        else "no detectado"
    )
    detected_merchant_str = analysis.detected_merchant or "no detectado"

    checks = [
        ProofCheck(
            id="receipt",
            label="Validez del comprobante",
            passed=analysis.is_valid_receipt,
            detail=analysis.reasoning,
        ),
        ProofCheck(
            id="amount",
            label="Monto",
            passed=amount_ok,
            detail=(
                f"Detectado: {detected_amount_str}; operación: {event.amount} {event.from_currency} (±2%)."
            ),
        ),
        ProofCheck(
            id="payee",
            label="Comercio / Destinatario",
            passed=merchant_ok,
            detail=(
                f"Detectado: '{detected_merchant_str}'; esperado: '{event.merchant_or_target}'."
            ),
        ),
        ProofCheck(
            id="unused_file",
            label="Archivo sin uso anterior",
            passed=unused,
            detail=(
                "No se había presentado en otra operación."
                if unused
                else "Este mismo archivo ya se presentó en otra operación."
            ),
        ),
        ProofCheck(
            id="risk",
            label="Nivel de riesgo",
            passed=risk_ok,
            detail=(
                "Riesgo revisable mediante comprobante."
                if risk_ok
                else "Destino marcado como alto riesgo: requiere revisión de Soporte Belo."
            ),
        ),
    ]
    return ProofRecord(
        sha256=digest,
        file_type=file_type,
        size_bytes=len(data),
        declared_amount=str(analysis.detected_amount) if analysis.detected_amount is not None else None,
        declared_payee=analysis.detected_merchant,
        detected_amount=analysis.detected_amount,
        detected_currency=analysis.detected_currency,
        detected_merchant=analysis.detected_merchant,
        reasoning=analysis.reasoning,
        passed=all(check.passed for check in checks),
        checks=checks,
    )


def store_proof(record: ProofRecord, data: bytes) -> None:
    """Keep the file under a name derived from its content, never from user input."""
    folder = Path(settings.PROOFS_DIR) if settings.PROOFS_DIR else _DEFAULT_PROOFS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{record.sha256}.{record.file_type}").write_bytes(data)


def proof_hashes(logs: Iterable[AuditStepEntry]) -> set[str]:
    return {
        str(entry.metadata.get("sha256"))
        for entry in logs
        if entry.stage == PROOF_SUBMITTED and entry.metadata.get("sha256")
    }


def build_case(proposal: ProposalResponse, logs: Iterable[AuditStepEntry]) -> SecurityCase:
    proof: Optional[ProofRecord] = None
    ticket_dict: dict = {}
    attempts = 0
    for entry in sorted(logs, key=lambda item: item.step_order):
        if entry.stage == PROOF_SUBMITTED:
            attempts += 1
            proof = ProofRecord.model_validate({**entry.metadata, "submitted_at": entry.created_at})
        elif entry.stage == SUPPORT_STAGE:
            ticket_dict = entry.metadata.get(SUPPORT_KEY) or ticket_dict

    ticket_obj = SupportTicket.model_validate(ticket_dict) if ticket_dict else None
    held = proposal.status == "SUSPICIOUS_HOLD"
    risk = risk_level(proposal)
    attempts_left = max(0, MAX_PROOF_ATTEMPTS - attempts)
    status = ticket_dict.get("status")
    resolved = status == "RESOLVED"
    in_review = status == "IN_REVIEW"
    verified = proof is not None and proof.passed
    can_approve = held and not in_review and (resolved or (risk == "REVIEW" and verified))

    if not held:
        next_step = "La operación ya no está retenida."
    elif in_review:
        next_step = (
            f"El agente escaló el caso automáticamente a Soporte Belo "
            f"(Ticket {ticket_dict.get('ticket_id', '')})."
        )
    elif can_approve:
        next_step = (
            "Soporte Belo resolvió el caso. Ahora decides tú."
            if resolved
            else "El comprobante fue validado por el agente. Ya puedes aprobar la operación."
        )
    elif risk == "HIGH":
        next_step = (
            "El destino es de alto riesgo: un comprobante no basta. "
            "El caso requiere revisión de Soporte Belo o rechazo."
        )
    elif proof is None:
        next_step = "Adjunta un comprobante o factura para que el agente lo verifique."
    else:
        next_step = "El comprobante no superó la verificación del agente."

    return SecurityCase(
        proposal_id=proposal.id,
        held=held,
        risk=risk,
        proof=proof,
        attempts_left=attempts_left,
        ticket_id=ticket_dict.get("ticket_id"),
        ticket_status=status,
        ticket=ticket_obj,
        can_submit_proof=held and not in_review and attempts_left > 0,
        can_approve=can_approve,
        next_step=next_step,
    )
