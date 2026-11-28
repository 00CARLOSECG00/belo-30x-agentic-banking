"""UC12 tests: escalating a high-risk operation to a simulated Belo Support ticket.

Runs fully offline against the in-memory store: no Supabase, no Groq, no RPC and no
price API, so the suite is safe to run during the hackathon with or without network.
"""

from __future__ import annotations

import os
import unittest
from decimal import Decimal

# Force offline/mock behaviour before the app is imported.
os.environ.setdefault("MOCK_MODE", "true")
os.environ.setdefault("DRY_RUN", "true")
os.environ.setdefault("SUPABASE_URL", "")
os.environ.setdefault("SUPABASE_KEY", "")
os.environ.setdefault("GROQ_API_KEY", "")

from fastapi.testclient import TestClient  # noqa: E402

from app.core.security import create_access_token, hash_password  # noqa: E402
from app.db.repositories import create_proposal, create_registered_user  # noqa: E402
from app.db.session import memory_store  # noqa: E402
from app.main import app  # noqa: E402
from app.schemas.events import NormalizedEvent  # noqa: E402
from app.schemas.proposals import ProposalCreate, ProposalStatus  # noqa: E402
from app.support.tickets import build_ticket_id  # noqa: E402


def _event(merchant: str = "Tornado Mixer Unknown") -> NormalizedEvent:
    return NormalizedEvent(
        source="USER_PROMPT",
        event_type="PAYMENT",
        amount=Decimal("90.00"),
        from_currency="USDT",
        to_currency="USDT",
        from_chain="arbitrum",
        to_chain="arbitrum",
        merchant_or_target=merchant,
        category="OTHER",
        is_recurring=False,
        confidence_score=Decimal("0.9"),
    )


class SupportEscalationTests(unittest.TestCase):
    """Covers POST /api/proposals/{id}/escalate and GET .../support-ticket."""

    def setUp(self) -> None:
        memory_store.clear()
        self.client = TestClient(app)
        user = create_registered_user(
            belotag="$uc12",
            full_name="Demo UC12",
            email="uc12@demo.test",
            password_hash=hash_password("Secreta123"),
        )
        self.user_id = str(user["id"])
        token = create_access_token(self.user_id, "$uc12")
        self.headers = {"Authorization": f"Bearer {token}"}

    def _proposal(self, status: ProposalStatus = "SUSPICIOUS_HOLD", merchant: str = "Tornado Mixer Unknown"):
        return create_proposal(
            ProposalCreate(
                user_id=self.user_id,
                normalized_event=_event(merchant),
                selected_route=None,
                alternative_routes=[],
                candidate_routes=[],
                status=status,
                approval_mode=None,
                human_explanation="Operación retenida por seguridad.",
                rule_evaluation_reason="Retención preventiva: destino de alto riesgo.",
            )
        )

    def test_escalate_creates_ticket_in_review(self) -> None:
        proposal = self._proposal()
        response = self.client.post(
            f"/api/proposals/{proposal.id}/escalate",
            headers=self.headers,
            json={"user_comment": "No reconozco este destino."},
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        ticket = body["ticket"]

        self.assertFalse(body["already_escalated"])
        self.assertEqual(ticket["ticket_id"], build_ticket_id(proposal.id))
        self.assertTrue(ticket["ticket_id"].startswith("BELO-SUP-"))
        self.assertEqual(ticket["status"], "IN_REVIEW")
        self.assertEqual(ticket["risk_level"], "HIGH")
        self.assertEqual(ticket["proposal_status"], "SUSPICIOUS_HOLD")
        self.assertEqual(ticket["user_comment"], "No reconozco este destino.")
        self.assertIn("Tornado Mixer Unknown", ticket["case_summary"])
        self.assertIn("No reconozco este destino.", ticket["case_summary"])

    def test_escalation_is_recorded_in_audit_logs(self) -> None:
        proposal = self._proposal()
        self.client.post(
            f"/api/proposals/{proposal.id}/escalate", headers=self.headers, json={}
        )

        audit = self.client.get(f"/api/proposals/{proposal.id}/audit", headers=self.headers).json()
        steps = [entry for entry in audit if entry["stage"] == "ESCALATED_TO_SUPPORT"]
        self.assertEqual(len(steps), 1)
        step = steps[0]
        self.assertEqual(step["actor"], "COMPLIANCE")
        self.assertIn(build_ticket_id(proposal.id), step["summary"])
        self.assertEqual(
            step["metadata"]["support_ticket"]["ticket_id"], build_ticket_id(proposal.id)
        )

    def test_escalating_twice_is_idempotent(self) -> None:
        proposal = self._proposal()
        first = self.client.post(
            f"/api/proposals/{proposal.id}/escalate", headers=self.headers, json={}
        ).json()
        second = self.client.post(
            f"/api/proposals/{proposal.id}/escalate", headers=self.headers, json={}
        ).json()

        self.assertFalse(first["already_escalated"])
        self.assertTrue(second["already_escalated"])
        self.assertEqual(first["ticket"]["ticket_id"], second["ticket"]["ticket_id"])

        audit = self.client.get(f"/api/proposals/{proposal.id}/audit", headers=self.headers).json()
        escalations = [e for e in audit if e["stage"] == "ESCALATED_TO_SUPPORT"]
        self.assertEqual(len(escalations), 1, "Re-escalating must not duplicate audit steps")

    def test_get_ticket_returns_null_before_escalation(self) -> None:
        proposal = self._proposal()
        response = self.client.get(
            f"/api/proposals/{proposal.id}/support-ticket", headers=self.headers
        )
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json())

    def test_get_ticket_returns_ticket_after_escalation(self) -> None:
        proposal = self._proposal()
        self.client.post(
            f"/api/proposals/{proposal.id}/escalate", headers=self.headers, json={}
        )
        body = self.client.get(
            f"/api/proposals/{proposal.id}/support-ticket", headers=self.headers
        ).json()
        self.assertEqual(body["ticket_id"], build_ticket_id(proposal.id))
        self.assertEqual(body["status"], "IN_REVIEW")

    def test_blocked_rule_escalates_with_medium_risk(self) -> None:
        proposal = self._proposal(status="BLOCKED_RULE", merchant="ElectroStore Externo")
        body = self.client.post(
            f"/api/proposals/{proposal.id}/escalate", headers=self.headers, json={}
        ).json()
        self.assertEqual(body["ticket"]["risk_level"], "MEDIUM")

    def test_low_risk_proposal_cannot_be_escalated(self) -> None:
        proposal = self._proposal(status="EXECUTED", merchant="AWS")
        response = self.client.post(
            f"/api/proposals/{proposal.id}/escalate", headers=self.headers, json={}
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("EXECUTED", response.json()["detail"])

    def test_another_user_cannot_escalate(self) -> None:
        proposal = self._proposal()
        intruder = create_registered_user(
            belotag="$intruso",
            full_name="Otro",
            email="otro@demo.test",
            password_hash=hash_password("Secreta123"),
        )
        token = create_access_token(str(intruder["id"]), "$intruso")
        headers = {"Authorization": f"Bearer {token}"}
        response = self.client.post(
            f"/api/proposals/{proposal.id}/escalate", headers=headers, json={}
        )
        self.assertEqual(response.status_code, 403)

    def test_magic_link_caller_without_session_can_escalate(self) -> None:
        """The mobile approval page has no session; a valid X-Approval-Token allows escalation."""
        from app.core.security import create_magic_link_token

        proposal = self._proposal()
        magic_token = create_magic_link_token(proposal.id, self.user_id, action="approve")
        response = self.client.post(
            f"/api/proposals/{proposal.id}/escalate",
            headers={"X-Approval-Token": magic_token},
            json={},
        )
        self.assertEqual(response.status_code, 200, response.text)
        ticket_res = self.client.get(
            f"/api/proposals/{proposal.id}/support-ticket",
            headers={"X-Approval-Token": magic_token},
        )
        self.assertEqual(ticket_res.status_code, 200, ticket_res.text)

    def test_anonymous_caller_without_session_or_token_is_rejected(self) -> None:
        proposal = self._proposal()
        res_post = self.client.post(f"/api/proposals/{proposal.id}/escalate", json={})
        self.assertEqual(res_post.status_code, 401)
        res_get = self.client.get(f"/api/proposals/{proposal.id}/support-ticket")
        self.assertEqual(res_get.status_code, 401)

    def test_invalid_token_is_rejected(self) -> None:
        proposal = self._proposal()
        response = self.client.post(
            f"/api/proposals/{proposal.id}/escalate",
            headers={"Authorization": "Bearer no-es-un-token"},
            json={},
        )
        self.assertEqual(response.status_code, 401)

    def test_unknown_proposal_returns_404(self) -> None:
        response = self.client.post(
            "/api/proposals/no-existe/escalate", headers=self.headers, json={}
        )
        self.assertEqual(response.status_code, 404)

    def test_ticket_id_is_stable_per_proposal(self) -> None:
        self.assertEqual(build_ticket_id("abc-123"), build_ticket_id("abc-123"))
        self.assertNotEqual(build_ticket_id("abc-123"), build_ticket_id("abc-124"))


if __name__ == "__main__":
    unittest.main()
