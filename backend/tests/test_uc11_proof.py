"""UC11: proof of support for held operations. Runs offline, in memory.

    cd backend
    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from support import ApiCase, setUpModule, tearDownModule  # noqa: E402,F401  (also isolates)

from app import main  # noqa: E402
from app.cases import security_case as cases  # noqa: E402
from app.core import security  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.notifications import telegram  # noqa: E402

FLAGGED = "tornado mixer"


def png(seed: str = "factura") -> bytes:
    return b"\x89PNG\r\n\x1a\n" + seed.encode()


class CaseTest(ApiCase):
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        patcher = mock.patch.object(settings, "PROOFS_DIR", folder.name)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.user_id, self.owner = self.account()

    def held(self, amount="500", merchant="Tienda Nueva") -> str:
        body = self.event(self.user_id, self.owner, amount=amount, merchant=merchant).json()
        self.assertEqual(body["proposal"]["status"], "SUSPICIOUS_HOLD")
        return body["proposal"]["id"]

    def case(self, proposal_id: str) -> dict:
        response = self.client.get(f"/api/proposals/{proposal_id}/case", headers=self.owner)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def upload(self, proposal_id, data=None, amount="500", payee="Tienda Nueva", headers=None):
        return self.client.post(
            f"/api/proposals/{proposal_id}/proof",
            headers=self.owner if headers is None else headers,
            json={
                "content_base64": base64.b64encode(png() if data is None else data).decode(),
                "amount": amount,
                "payee": payee,
            },
        )

    def checks(self, response) -> dict[str, bool]:
        return {c["id"]: c["passed"] for c in response.json()["proof"]["checks"]}

    def usdt(self) -> str:
        assets = self.client.get(f"/api/users/{self.user_id}/balances", headers=self.owner).json()["assets"]
        return next(a["balance"] for a in assets if a["ticker"] == "USDT")


class ProofTests(CaseTest):
    def test_a_held_operation_cannot_be_approved_without_proof(self):
        proposal_id = self.held()
        response = self.decide(proposal_id, headers=self.owner)
        self.assertEqual(response.status_code, 409)
        self.assertIn("comprobante", response.json()["detail"])
        self.assertEqual(self.status_of(proposal_id), "SUSPICIOUS_HOLD")
        self.assertEqual(self.usdt(), "1000.00")

    def test_it_can_always_be_rejected(self):
        proposal_id = self.held()
        response = self.decide(proposal_id, "REJECT", headers=self.owner)
        self.assertEqual(response.json()["status"], "REJECTED")
        self.assertEqual(self.usdt(), "1000.00")

    def test_the_signed_link_does_not_skip_the_proof(self):
        proposal_id = self.held()
        link = security.create_magic_link_token(proposal_id, self.user_id)
        self.assertEqual(self.decide(proposal_id, link=link).status_code, 409)
        sent = self.upload(proposal_id, headers={"X-Approval-Token": link})
        self.assertTrue(sent.json()["can_approve"], sent.text)
        self.assertEqual(self.decide(proposal_id, link=link).json()["status"], "EXECUTED")

    def test_a_rejection_link_cannot_attach_proofs(self):
        proposal_id = self.held()
        link = security.create_magic_link_token(proposal_id, self.user_id, action="reject")
        self.assertEqual(
            self.upload(proposal_id, headers={"X-Approval-Token": link}).status_code, 401
        )

    def test_a_matching_proof_unlocks_the_human_decision(self):
        proposal_id = self.held()
        before = self.case(proposal_id)
        self.assertEqual((before["risk"], before["can_approve"]), ("REVIEW", False))

        data = png()
        response = self.upload(proposal_id, data)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["can_approve"])
        self.assertTrue(all(self.checks(response).values()))
        self.assertEqual(self.status_of(proposal_id), "SUSPICIOUS_HOLD")  # nothing runs by itself

        stored = self.folder / f"{hashlib.sha256(data).hexdigest()}.png"
        self.assertEqual(stored.read_bytes(), data)
        self.assertNotIn(base64.b64encode(data).decode(), str(self.audit(proposal_id)))

        self.assertEqual(self.decide(proposal_id, headers=self.owner).json()["status"], "EXECUTED")
        self.assertEqual(self.usdt(), "500.00")

    def test_wrong_amount_or_payee_keeps_the_hold(self):
        proposal_id = self.held()
        wrong_amount = self.upload(proposal_id, amount="50")
        self.assertEqual(self.checks(wrong_amount), {"amount": False, "payee": True, "unused_file": True})
        wrong_payee = self.upload(proposal_id, png("otra"), payee="Otro Comercio")
        self.assertEqual(self.checks(wrong_payee), {"amount": True, "payee": False, "unused_file": True})
        self.assertFalse(wrong_payee.json()["can_approve"])
        self.assertEqual(self.decide(proposal_id, headers=self.owner).status_code, 409)

    def test_the_latest_proof_is_the_one_that_counts(self):
        proposal_id = self.held()
        self.upload(proposal_id, amount="50")
        self.assertTrue(self.upload(proposal_id).json()["can_approve"])
        self.assertFalse(self.upload(proposal_id, amount="50").json()["can_approve"])

    def test_the_same_file_does_not_support_two_operations(self):
        first, second = self.held(), self.held(amount="520")
        self.assertTrue(self.upload(first).json()["can_approve"])
        reused = self.upload(second, amount="520")
        self.assertFalse(self.checks(reused)["unused_file"])
        self.assertFalse(reused.json()["can_approve"])

    def test_a_flagged_destination_is_not_released_by_a_document(self):
        proposal_id = self.held(amount="60", merchant=FLAGGED)
        response = self.upload(proposal_id, amount="60", payee=FLAGGED)
        self.assertTrue(response.json()["proof"]["passed"])
        self.assertEqual(response.json()["risk"], "HIGH")
        self.assertFalse(response.json()["can_approve"])
        self.assertIn("Soporte", response.json()["next_step"])
        self.assertEqual(self.decide(proposal_id, headers=self.owner).status_code, 409)

    def test_only_real_images_or_pdf_within_the_size_limit(self):
        proposal_id = self.held()
        self.assertEqual(self.upload(proposal_id, b"<script>alert(1)</script>").status_code, 415)
        too_big = png() + b"0" * cases.MAX_PROOF_BYTES
        self.assertEqual(self.upload(proposal_id, too_big).status_code, 413)
        broken = self.client.post(
            f"/api/proposals/{proposal_id}/proof",
            headers=self.owner,
            json={"content_base64": "no es base64", "amount": "500", "payee": "x"},
        )
        self.assertEqual(broken.status_code, 400)
        self.assertEqual(self.case(proposal_id)["attempts_left"], cases.MAX_PROOF_ATTEMPTS)
        self.assertEqual(list(self.folder.iterdir()), [])
        for data in (b"%PDF-1.7 x", b"\xff\xd8\xff x", b"RIFF0000WEBP x"):
            self.assertEqual(self.upload(proposal_id, data).status_code, 200, data)

    def test_data_urls_from_the_browser_are_accepted(self):
        proposal_id = self.held()
        response = self.client.post(
            f"/api/proposals/{proposal_id}/proof",
            headers=self.owner,
            json={
                "content_base64": "data:image/png;base64," + base64.b64encode(png()).decode(),
                "amount": "500.00",
                "payee": "$tienda_nueva S.A.",
            },
        )
        self.assertTrue(response.json()["can_approve"], response.text)

    def test_attempts_are_limited(self):
        proposal_id = self.held()
        for number in range(cases.MAX_PROOF_ATTEMPTS):
            self.assertEqual(self.upload(proposal_id, png(str(number)), amount="1").status_code, 200)
        self.assertEqual(self.upload(proposal_id).status_code, 429)

    def test_only_held_operations_take_proofs(self):
        proposal_id = self.event(self.user_id, self.owner).json()["proposal"]["id"]
        self.assertEqual(self.upload(proposal_id, amount="40").status_code, 400)
        self.assertFalse(self.case(proposal_id)["held"])
        self.assertEqual(self.decide(proposal_id, headers=self.owner).status_code, 200)

    def test_case_and_proof_are_private(self):
        proposal_id = self.held()
        _, stranger = self.account("$eva")
        for headers, expected in (({}, 401), (stranger, 403), ({"X-Approval-Token": "1.abc"}, 401)):
            url = f"/api/proposals/{proposal_id}/case"
            self.assertEqual(self.client.get(url, headers=headers).status_code, expected)
            self.assertEqual(self.upload(proposal_id, headers=headers).status_code, expected)
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_the_audit_pdf_includes_the_proof(self):
        proposal_id = self.held()
        self.upload(proposal_id, payee="Tienda Nueva → ok")
        response = self.client.get(f"/api/proposals/{proposal_id}/audit-pdf", headers=self.owner)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.content.startswith(b"%PDF-"))

    def test_the_telegram_alert_asks_for_the_proof(self):
        messages: list[str] = []

        async def fake_api(method, payload, timeout=6.0):
            messages.append(payload.get("text", ""))
            return {"ok": True}

        for patcher in (
            mock.patch.object(settings, "TELEGRAM_BOT_TOKEN", secrets.token_hex(8)),
            mock.patch.object(settings, "TELEGRAM_CHAT_ID", "4242"),
            mock.patch.object(settings, "ALERT_BELOTAG", "ana"),
            mock.patch.object(telegram, "call_api", fake_api),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.held()
        self.assertIn("adjunta un comprobante", messages[-1])


class SupportTicketTests(unittest.TestCase):
    """The ticket belongs to UC12; here it is only read from the audit trail."""

    def proposal(self, merchant="Tienda Nueva"):
        event = SimpleNamespace(merchant_or_target=merchant)
        return SimpleNamespace(id="p1", status="SUSPICIOUS_HOLD", normalized_event=event)

    def entry(self, order, stage, metadata):
        return SimpleNamespace(
            step_order=order, stage=stage, metadata=metadata, created_at=datetime.now(timezone.utc)
        )

    def proof(self, order):
        return self.entry(
            order,
            cases.PROOF_SUBMITTED,
            {
                "sha256": "a" * 64,
                "file_type": "png",
                "size_bytes": 10,
                "declared_amount": "500",
                "declared_payee": "Tienda Nueva",
                "passed": True,
                "checks": [],
            },
        )

    def ticket(self, order, status):
        data = {cases.SUPPORT_KEY: {"ticket_id": "BELO-SUP-ABC123", "status": status}}
        return self.entry(order, cases.SUPPORT_STAGE, data)

    def test_a_ticket_in_review_blocks_even_a_matching_proof(self):
        case = cases.build_case(self.proposal(), [self.proof(1), self.ticket(2, "IN_REVIEW")])
        self.assertFalse(case.can_approve)
        self.assertIn("BELO-SUP-ABC123", case.next_step)

    def test_a_resolved_ticket_releases_the_operation(self):
        case = cases.build_case(self.proposal(FLAGGED), [self.ticket(1, "RESOLVED")])
        self.assertTrue(case.can_approve)


if __name__ == "__main__":
    unittest.main()
