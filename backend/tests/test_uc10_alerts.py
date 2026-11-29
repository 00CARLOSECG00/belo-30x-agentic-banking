"""UC10 (alerts), the approval links built on UC3, and the access rules. Runs offline.

    cd backend
    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import asyncio
import secrets
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from support import ApiCase, setUpModule, tearDownModule  # noqa: E402,F401  (also isolates)

import httpx  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from app import main  # noqa: E402
from app.core import security  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.notifications import channels, telegram  # noqa: E402
from app.notifications.magic_link import (  # noqa: E402
    MagicLinkError,
    create_magic_token,
    verify_magic_token,
)
from app.schemas.proposals import HumanDecisionRequest  # noqa: E402

CHAT_ID = "4242"


def signed_part(url: str) -> str:
    assert "#t=" in url, url
    return url.split("#t=", 1)[1]


def issued_an_hour_ago():
    return mock.patch.object(security.time, "time", return_value=time.time() - 3600)


class MagicLinkTokenTests(unittest.TestCase):
    def test_round_trip_returns_the_expiry_of_the_team_token(self):
        value, expires_at = create_magic_token("p1", "u1")
        self.assertAlmostEqual(expires_at, time.time() + 30 * 60, delta=5)
        self.assertEqual(verify_magic_token(value, "p1", "u1", "APPROVE"), expires_at)
        self.assertEqual(security.verify_magic_link_token(value)["action"], "decide")

    def test_rejects_other_proposal_other_user_and_tampering(self):
        value, _ = create_magic_token("p1", "u1")
        for bad, proposal, user in [
            (value, "p2", "u1"),
            (value, "p1", "u2"),
            (value[:-3], "p1", "u1"),
            ("", "p1", "u1"),
            ("abc.def.ghi", "p1", "u1"),
        ]:
            with self.assertRaises(MagicLinkError, msg=bad):
                verify_magic_token(bad, proposal, user)

    def test_an_email_link_only_allows_its_own_action(self):
        value = security.create_magic_link_token("p1", "u1", action="reject")
        verify_magic_token(value, "p1", "u1", "REJECT")
        with self.assertRaises(MagicLinkError):
            verify_magic_token(value, "p1", "u1", "APPROVE")

    def test_expires(self):
        with issued_an_hour_ago():
            value = security.create_magic_link_token("p1", "u1")
        with self.assertRaisesRegex(MagicLinkError, "expirado"):
            verify_magic_token(value, "p1", "u1")


class DecisionAccessTests(ApiCase):
    def test_nobody_decides_without_session_or_link(self):
        *_, proposal_id, _notification = self.pending()
        self.assertEqual(self.decide(proposal_id).status_code, 401)
        self.assertEqual(self.status_of(proposal_id), "PENDING_APPROVAL")

    def test_link_approves_without_session_and_only_once(self):
        *_, proposal_id, notification = self.pending()
        link = signed_part(notification["magic_link"])
        first = self.decide(proposal_id, link=link)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json()["status"], "EXECUTED")
        self.assertEqual(self.decide(proposal_id, link=link).status_code, 400)

        trail = self.audit(proposal_id)
        decision = next(e for e in trail if e["stage"] == "HUMAN_DECISION")
        self.assertEqual(decision["metadata"]["auth_method"], "magic_link")
        self.assertEqual(decision["metadata"]["decided_via"], "MOBILE_LINK")
        self.assertNotIn(link.rsplit(".", 1)[1], str(trail))
        self.assertNotIn("#t=", str(trail))

    def test_link_rejects_without_moving_money(self):
        user_id, headers, proposal_id, notification = self.pending()
        before = self.client.get(f"/api/users/{user_id}/balances", headers=headers).json()["total_usd"]
        response = self.decide(proposal_id, "REJECT", link=signed_part(notification["magic_link"]))
        self.assertEqual(response.json()["status"], "REJECTED")
        after = self.client.get(f"/api/users/{user_id}/balances", headers=headers).json()["total_usd"]
        self.assertEqual(before, after)

    def test_link_of_another_proposal_is_refused(self):
        user_id, headers, first_id, first = self.pending()
        second_id = self.event(user_id, headers, amount="41").json()["proposal"]["id"]
        response = self.decide(second_id, link=signed_part(first["magic_link"]))
        self.assertEqual(response.status_code, 401)
        self.assertEqual(self.status_of(second_id), "PENDING_APPROVAL")
        self.assertEqual(self.status_of(first_id), "PENDING_APPROVAL")

    def test_expired_link_is_refused(self):
        user_id, _headers, proposal_id, _notification = self.pending()
        with issued_an_hour_ago():
            old = security.create_magic_link_token(proposal_id, user_id)
        response = self.decide(proposal_id, link=old)
        self.assertEqual(response.status_code, 401)
        self.assertIn("expirado", response.json()["detail"])

    def test_session_decides_only_own_proposals(self):
        _, owner, proposal_id, _ = self.pending()
        _, stranger = self.account("$eva")
        self.assertEqual(self.decide(proposal_id, headers=stranger).status_code, 403)
        self.assertEqual(self.decide(proposal_id, headers=owner).status_code, 200)

    def test_detail_tells_how_the_caller_may_decide(self):
        _, owner, proposal_id, notification = self.pending()
        url = f"/api/proposals/{proposal_id}"
        anonymous = self.client.get(url)
        self.assertEqual(anonymous.json()["approval_access"], "none")
        self.assertNotIn("#t=", anonymous.text)
        self.assertEqual(self.client.get(url, headers=owner).json()["approval_access"], "session")
        link = signed_part(notification["magic_link"])
        with_link = self.client.get(url, headers={"X-Approval-Token": link}).json()
        self.assertEqual(with_link["approval_access"], "magic_link")
        self.assertTrue(with_link["link_expires_at"])
        bad = self.client.get(url, headers={"X-Approval-Token": "1.abc"})
        self.assertEqual(bad.status_code, 401)

    def test_only_the_owner_gets_new_links_while_pending(self):
        _, owner, proposal_id, _ = self.pending()
        _, stranger = self.account("$eva")
        url = f"/api/proposals/{proposal_id}/magic-link"
        self.assertEqual(self.client.post(url).status_code, 401)
        self.assertEqual(self.client.post(url, headers=stranger).status_code, 403)
        issued = self.client.post(url, headers=owner)
        self.assertEqual(issued.status_code, 200, issued.text)
        self.assertEqual(issued.json()["ttl_minutes"], 30)
        link = signed_part(issued.json()["url"])
        self.assertEqual(self.decide(proposal_id, "REJECT", link=link).status_code, 200)
        self.assertEqual(self.client.post(url, headers=owner).status_code, 400)

    def test_two_simultaneous_decisions_execute_once(self):
        *_, proposal_id, _ = self.pending()
        original = main.executor_service.execute_route
        calls = []

        async def slow(**kwargs):
            calls.append(kwargs["proposal_id"])
            await asyncio.sleep(0.05)
            return await original(**kwargs)

        async def both():
            request = HumanDecisionRequest(decision="APPROVE")
            proposal = main.get_proposal(proposal_id)
            return await asyncio.gather(
                main._execute_human_decision(proposal, request, "session"),
                main._execute_human_decision(proposal, request),
                return_exceptions=True,
            )

        with mock.patch.object(main.executor_service, "execute_route", slow):
            results = asyncio.run(both())
        errors = [r for r in results if isinstance(r, HTTPException)]
        self.assertEqual(len(calls), 1)
        self.assertEqual([e.status_code for e in errors], [409])


class AccountAccessTests(ApiCase):
    def test_user_events_need_the_owner_session(self):
        user_id, owner = self.account()
        _, stranger = self.account("$eva")
        self.assertEqual(self.event(user_id, {}).status_code, 401)
        self.assertEqual(self.event(user_id, stranger).status_code, 403)
        self.assertEqual(self.event(user_id, stranger, source="MCP_ALERT").status_code, 403)
        url = f"/api/events/simulate/subscription_aws_35?user_id={user_id}"
        self.assertEqual(self.client.post(url).status_code, 401)
        self.assertEqual(self.client.post(url, headers=stranger).status_code, 403)
        self.assertEqual(self.client.post(url, headers=owner).status_code, 200)

    def test_machine_events_arrive_without_session_but_never_execute_alone(self):
        user_id, owner = self.account()
        recurring = dict(amount="35", merchant="AWS", source="MCP_ALERT", recurring=True)
        response = self.event(user_id, {}, **recurring)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["proposal"]["status"], "PENDING_APPROVAL")
        self.assertNotIn("#t=", response.text)
        self.assertNotIn("token=", response.text)
        balances = self.client.get(f"/api/users/{user_id}/balances", headers=owner).json()["assets"]
        self.assertEqual(next(a["balance"] for a in balances if a["ticker"] == "USDT"), "1000.00")
        # The same event sent by the owner follows the rules as before.
        owned = self.event(user_id, owner, **recurring).json()
        self.assertEqual(owned["proposal"]["status"], "EXECUTED")

    def test_machine_scenarios_and_unknown_users(self):
        user_id, _ = self.account()
        url = "/api/events/simulate/income_800_usdt?user_id="
        self.assertEqual(self.client.post(url + user_id).status_code, 200)
        self.assertEqual(self.client.post(url + "no-existe").status_code, 404)

    def test_rules_change_only_with_the_owner_session(self):
        user_id, owner = self.account()
        _, stranger = self.account("$eva")
        url = f"/api/users/{user_id}/rules"
        rules = self.client.get(url).json()
        rules["max_single_tx_usd"] = "9999"
        self.assertEqual(self.client.put(url, json=rules).status_code, 401)
        self.assertEqual(self.client.put(url, json=rules, headers=stranger).status_code, 403)
        self.assertEqual(self.client.put(url, json=rules, headers=owner).status_code, 200)

    def test_quick_access_never_opens_a_password_account(self):
        self.account("$ana")
        for tag in ("$ana", "ana", "$ANA"):
            response = self.client.post("/api/users/onboard", json={"belotag": tag})
            self.assertEqual(response.status_code, 401, tag)
            self.assertNotIn("access_token", response.json())

    def test_quick_access_still_works_without_password(self):
        for _ in range(2):
            response = self.client.post("/api/users/onboard", json={"belotag": "$nuevo"})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertTrue(response.json()["access_token"])


class AlertTests(ApiCase):
    def setUp(self):
        super().setUp()
        self.calls: list[tuple[str, dict]] = []

        async def fake_api(method, payload, timeout=6.0):
            self.calls.append((method, payload))
            return {"ok": True, "result": []}

        for patcher in (
            mock.patch.object(settings, "TELEGRAM_BOT_TOKEN", secrets.token_hex(8)),
            mock.patch.object(settings, "TELEGRAM_CHAT_ID", CHAT_ID),
            mock.patch.object(settings, "ALERT_BELOTAG", "ana"),
            mock.patch.object(telegram, "call_api", fake_api),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def sent(self, method="sendMessage") -> list[dict]:
        return [payload for name, payload in self.calls if name == method]

    def buttons(self, payload: dict) -> list[dict]:
        return [b for row in payload.get("reply_markup", {}).get("inline_keyboard", []) for b in row]

    def tap(self, data: str, chat_id: str = CHAT_ID) -> None:
        update = {
            "callback_query": {
                "id": "q1",
                "data": data,
                "message": {"message_id": 7, "text": "alerta", "chat": {"id": int(chat_id)}},
            }
        }
        asyncio.run(telegram.handle_update(update, main._decide_from_telegram))

    def test_pending_operation_alerts_with_link_and_two_buttons(self):
        *_, proposal_id, notification = self.pending()
        self.assertEqual(notification["channels"]["telegram"], "sent")
        self.assertEqual(notification["channels"]["webhook"], "not_configured")
        (message,) = self.sent()
        self.assertEqual(message["chat_id"], CHAT_ID)
        self.assertIn("#t=", message["text"])  # localhost cannot be a URL button
        self.assertEqual(
            [b["callback_data"][:3] for b in self.buttons(message)], ["ok:", "no:"]
        )
        self.assertTrue(all(len(b["callback_data"].encode()) <= 64 for b in self.buttons(message)))
        notified = next(e for e in self.audit(proposal_id) if e["stage"] == "NOTIFIED")
        self.assertIn("Telegram: enviado", notified["summary"])
        self.assertNotIn("#t=", str(notified))

    def test_public_frontend_gets_a_url_button(self):
        with mock.patch.object(settings, "FRONTEND_BASE_URL", "https://belo.example.com"):
            self.pending()
        (message,) = self.sent()
        urls = [b["url"] for b in self.buttons(message) if "url" in b]
        self.assertEqual(len(urls), 1)
        self.assertIn("#t=", urls[0])
        self.assertNotIn("#t=", message["text"])

    def test_held_operation_alerts_without_approve_button(self):
        user_id, headers = self.account()
        body = self.event(user_id, headers, merchant="tornado mixer").json()
        self.assertEqual(body["proposal"]["status"], "SUSPICIOUS_HOLD")
        (message,) = self.sent()
        self.assertEqual([b["callback_data"][:3] for b in self.buttons(message)], ["no:"])
        self.assertIn("retenida", message["text"])

    def test_a_forged_approval_cannot_release_a_held_operation(self):
        user_id, headers = self.account()
        proposal_id = self.event(user_id, headers, merchant="tornado mixer").json()["proposal"]["id"]
        data = self.buttons(self.sent()[0])[0]["callback_data"]
        self.tap("ok:" + data.split(":", 1)[1])
        self.assertEqual(self.status_of(proposal_id), "SUSPICIOUS_HOLD")

    def test_blocked_web_only_and_other_accounts_send_nothing(self):
        user_id, headers = self.account()
        blocked = self.event(user_id, headers, amount="200").json()
        self.assertEqual(blocked["proposal"]["status"], "BLOCKED_RULE")
        self.assertNotIn("channels", blocked["notification"])

        url = f"/api/users/{user_id}/rules"
        rules = self.client.get(url).json()
        rules["notification_channel"] = "WEB_ONLY"
        self.client.put(url, json=rules, headers=headers)
        web_only = self.event(user_id, headers).json()
        self.assertEqual(web_only["notification"]["channels"]["telegram"], "skipped")

        *_, notification = self.pending("$eva")
        self.assertEqual(notification["channels"]["telegram"], "skipped")
        self.assertEqual(self.sent(), [])

    def test_alerts_stay_off_until_an_owner_is_named(self):
        with mock.patch.object(settings, "ALERT_BELOTAG", ""):
            *_, notification = self.pending()
        self.assertEqual(notification["channels"]["telegram"], "not_configured")
        self.assertEqual(self.sent(), [])

    def test_a_failing_channel_does_not_break_the_operation(self):
        async def broken(method, payload, timeout=6.0):
            raise httpx.ConnectError("https://api.telegram.org/botSECRETO/sendMessage")

        with mock.patch.object(telegram, "call_api", broken):
            with self.assertLogs("app.notifications.channels", "WARNING") as logs:
                *_, proposal_id, notification = self.pending()
        self.assertEqual(notification["channels"]["telegram"], "failed")
        self.assertNotIn("SECRETO", "".join(logs.output) + str(self.audit(proposal_id)))

    def test_tap_approves_once_and_records_telegram(self):
        *_, proposal_id, _ = self.pending()
        approve = self.buttons(self.sent()[0])[0]["callback_data"]
        self.tap(approve)
        self.assertEqual(self.status_of(proposal_id), "EXECUTED")
        decision = next(e for e in self.audit(proposal_id) if e["stage"] == "HUMAN_DECISION")
        self.assertEqual(decision["metadata"]["decided_via"], "TELEGRAM")
        self.assertEqual(decision["metadata"]["auth_method"], "telegram_button")
        self.assertIn("ejecutada", self.sent("editMessageText")[0]["text"])

        self.tap(approve)
        self.assertIn("ya se usó", self.sent("answerCallbackQuery")[-1]["text"])
        executions = [e for e in self.audit(proposal_id) if e["stage"] == "MCP_EXECUTED"]
        self.assertEqual(len(executions), 1)

    def test_tap_from_another_chat_changes_nothing(self):
        *_, proposal_id, _ = self.pending()
        approve = self.buttons(self.sent()[0])[0]["callback_data"]
        self.tap(approve, chat_id="999")
        self.assertEqual(self.status_of(proposal_id), "PENDING_APPROVAL")
        self.tap(approve)  # the owner can still use it
        self.assertEqual(self.status_of(proposal_id), "EXECUTED")

    def test_expired_button_changes_nothing(self):
        *_, proposal_id, _ = self.pending()
        approve = self.buttons(self.sent()[0])[0]["callback_data"]
        with mock.patch.object(telegram.time, "time", return_value=time.time() + 3600):
            self.tap(approve)
        self.assertEqual(self.status_of(proposal_id), "PENDING_APPROVAL")

    def test_start_message_answers_with_the_chat_id(self):
        update = {"message": {"text": "/start", "chat": {"id": 777}}}
        asyncio.run(telegram.handle_update(update, main._decide_from_telegram))
        self.assertIn("777", self.sent()[0]["text"])

    def test_owner_can_resend_the_alert(self):
        _, owner, proposal_id, _ = self.pending()
        url = f"/api/proposals/{proposal_id}/notify"
        self.assertEqual(self.client.post(url).status_code, 401)
        response = self.client.post(url, headers=owner)
        self.assertEqual(response.json()["channels"]["telegram"], "sent")
        self.assertEqual(len(self.sent()), 2)

    def test_webhook_receives_the_signed_link(self):
        received = []
        real_client = httpx.AsyncClient

        def handler(request: httpx.Request) -> httpx.Response:
            received.append(request)
            return httpx.Response(200)

        def fake_client(**kwargs):
            return real_client(transport=httpx.MockTransport(handler), **kwargs)

        with mock.patch.object(settings, "ALERT_WEBHOOK_URL", "https://hooks.example.test/x"):
            with mock.patch.object(channels.httpx, "AsyncClient", fake_client):
                *_, proposal_id, notification = self.pending()
        self.assertEqual(notification["channels"]["webhook"], "sent")
        body = received[0].read().decode()
        self.assertIn(proposal_id, body)
        self.assertIn("#t=", body)


class EmailLinkTests(ApiCase):
    """UC3 as merged in main, running on the shared decision pipeline."""

    def pending_from_machine(self):
        user_id, owner = self.account()
        body = self.event(user_id, {}, source="BELO_INCOMING").json()
        proposal_id = body["proposal"]["id"]
        self.owners[proposal_id] = owner
        return user_id, owner, proposal_id, body["notification"]

    def magic(self, value: str, decision: str):
        return self.client.post(
            "/api/proposals/magic-decision", json={"token": value, "decision": decision}
        )

    def test_the_email_is_prepared_and_recorded_with_the_alert(self):
        *_, proposal_id, notification = self.pending_from_machine()
        self.assertEqual(notification["email_magic_link"]["mode"], "console_fallback")
        notified = [e for e in self.audit(proposal_id) if e["stage"] == "NOTIFIED"]
        self.assertEqual(len(notified), 1)
        self.assertIn("Magic Link por correo", notified[0]["summary"])
        self.assertNotIn("token=", str(notified))

    def test_the_email_link_decides_without_session(self):
        user_id, _, proposal_id, _ = self.pending_from_machine()
        value = security.create_magic_link_token(proposal_id, user_id, action="approve")
        self.assertEqual(self.magic(value, "reject").status_code, 403)
        first = self.magic(value, "approve")
        self.assertEqual(first.json()["status"], "EXECUTED", first.text)
        self.assertTrue(self.magic(value, "approve").json()["already_decided"])
        decision = next(e for e in self.audit(proposal_id) if e["stage"] == "HUMAN_DECISION")
        self.assertEqual(decision["metadata"]["auth_method"], "email_magic_link")


if __name__ == "__main__":
    unittest.main()
