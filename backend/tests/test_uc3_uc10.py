"""UC3 (signed approval links) and UC10 (alerts). Runs offline, in memory.

    cd backend
    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import asyncio
import os
import secrets
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

# No real service may be touched, whatever backend/.env contains.
ISOLATED = {
    "SUPABASE_URL": "",
    "SUPABASE_KEY": "",
    "SUPABASE_SERVICE_ROLE_KEY": "",
    "GROQ_API_KEY": "",
    "TELEGRAM_BOT_TOKEN": "",
    "TELEGRAM_CHAT_ID": "",
    "ALERT_WEBHOOK_URL": "",
    "ALERT_BELOTAG": "",
    "TELEGRAM_POLLING": True,
    "FRONTEND_URL": "http://localhost:3000",
    "MAGIC_LINK_TTL_MINUTES": 15,
    "MOCK_MODE": True,
    "DRY_RUN": True,
    "APP_SECRET_KEY": secrets.token_hex(24),
}
# Environment variables win over backend/.env if the app is first imported here.
os.environ.update({name: str(value) for name, value in ISOLATED.items()})
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import main  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.db import session  # noqa: E402
from app.db.session import memory_store  # noqa: E402
from app.mcp_belo.services.executor import ExecutorService  # noqa: E402
from app.mcp_belo.services.router import RoutingService  # noqa: E402
from app.notifications import channels, telegram  # noqa: E402
from app.notifications.magic_link import (  # noqa: E402
    MagicLinkError,
    create_magic_token,
    verify_magic_token,
)
from app.schemas.proposals import HumanDecisionRequest  # noqa: E402

PIN = secrets.token_hex(4)
CHAT_ID = "4242"

_module_patches: list = []


def setUpModule():
    """Another test module may have loaded the app, and backend/.env, before this one."""
    # The services keep the mode they were created with, so they are rebuilt as simulated.
    simulated = {
        "executor_service": ExecutorService(dry_run=True, mock_mode=True),
        "routing_service": RoutingService(),
    }
    in_memory = {
        "_supabase_client": None,
        "_supabase_initialized": False,
        "_fallback_active": False,
    }
    for target, values in ((settings, ISOLATED), (session, in_memory), (main, simulated)):
        for name, value in values.items():
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            _module_patches.append(patcher)


def tearDownModule():
    while _module_patches:
        _module_patches.pop().stop()


def signed_part(url: str) -> str:
    assert "#t=" in url, url
    return url.split("#t=", 1)[1]


class MagicLinkTokenTests(unittest.TestCase):
    def test_round_trip_returns_expiry(self):
        value, expires_at = create_magic_token("p1", "u1", now=1000)
        self.assertEqual(expires_at, 1000 + 15 * 60)
        self.assertEqual(verify_magic_token(value, "p1", "u1", now=1001), expires_at)

    def test_rejects_other_proposal_other_user_and_tampering(self):
        value, expires_at = create_magic_token("p1", "u1")
        signature = value.split(".", 1)[1]
        for bad, proposal, user in [
            (value, "p2", "u1"),
            (value, "p1", "u2"),
            (f"{expires_at + 3600}.{signature}", "p1", "u1"),
            (value[:-2], "p1", "u1"),
            ("", "p1", "u1"),
            ("abc.def", "p1", "u1"),
            ("²." + signature, "p1", "u1"),
            (f"{expires_at}.ñ", "p1", "u1"),
        ]:
            with self.assertRaises(MagicLinkError, msg=bad):
                verify_magic_token(bad, proposal, user)

    def test_expires(self):
        value, expires_at = create_magic_token("p1", "u1", now=1000)
        with self.assertRaisesRegex(MagicLinkError, "venció"):
            verify_magic_token(value, "p1", "u1", now=expires_at)


class ApiCase(unittest.TestCase):
    def setUp(self):
        memory_store.clear()
        telegram._grants.clear()
        self.client = TestClient(main.app)

    def account(self, tag: str = "$ana") -> tuple[str, dict[str, str]]:
        response = self.client.post(
            "/api/auth/register",
            json={"belotag": tag, "email": f"{tag[1:]}@example.test", "password": PIN},
        )
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        return body["user"]["id"], {"Authorization": f"Bearer {body['access_token']}"}

    def event(self, user_id: str, headers: dict[str, str], amount="40", merchant="Tienda Nueva"):
        return self.client.post(
            "/api/events/process",
            headers=headers,
            json={
                "user_id": user_id,
                "source": "USER_PROMPT",
                "raw_payload": {
                    "event_type": "PAYMENT",
                    "amount": amount,
                    "from_currency": "USDT",
                    "to_currency": "USDT",
                    "merchant_or_target": merchant,
                },
            },
        )

    def pending(self, tag: str = "$ana"):
        user_id, headers = self.account(tag)
        body = self.event(user_id, headers).json()
        self.assertEqual(body["proposal"]["status"], "PENDING_APPROVAL")
        return user_id, headers, body["proposal"]["id"], body["notification"]

    def decide(self, proposal_id: str, decision="APPROVE", headers=None, link=None):
        sent = dict(headers or {})
        if link:
            sent["X-Approval-Token"] = link
        return self.client.post(
            f"/api/proposals/{proposal_id}/decide", headers=sent, json={"decision": decision}
        )

    def status_of(self, proposal_id: str) -> str:
        return self.client.get(f"/api/proposals/{proposal_id}").json()["status"]

    def audit(self, proposal_id: str) -> list[dict]:
        return self.client.get(f"/api/proposals/{proposal_id}/audit").json()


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
        self.assertNotIn(link.split(".", 1)[1], str(trail))
        self.assertNotIn("#t=", str(trail))

    def test_link_rejects_without_moving_money(self):
        user_id, _headers, proposal_id, notification = self.pending()
        before = self.client.get(f"/api/users/{user_id}/balances").json()["total_usd"]
        response = self.decide(proposal_id, "REJECT", link=signed_part(notification["magic_link"]))
        self.assertEqual(response.json()["status"], "REJECTED")
        after = self.client.get(f"/api/users/{user_id}/balances").json()["total_usd"]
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
        old, _ = create_magic_token(proposal_id, user_id, now=time.time() - 3600)
        response = self.decide(proposal_id, link=old)
        self.assertEqual(response.status_code, 401)
        self.assertIn("venció", response.json()["detail"])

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
        self.assertEqual(issued.json()["ttl_minutes"], 15)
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
            return await asyncio.gather(
                main._decide_once(proposal_id, request, "session"),
                main._decide_once(proposal_id, request, "session"),
                return_exceptions=True,
            )

        with mock.patch.object(main.executor_service, "execute_route", slow):
            results = asyncio.run(both())
        errors = [r for r in results if isinstance(r, HTTPException)]
        self.assertEqual(len(calls), 1)
        self.assertEqual([e.status_code for e in errors], [409])


class AccountAccessTests(ApiCase):
    def test_events_need_the_owner_session(self):
        user_id, owner = self.account()
        _, stranger = self.account("$eva")
        self.assertEqual(self.event(user_id, {}).status_code, 401)
        self.assertEqual(self.event(user_id, stranger).status_code, 403)
        url = f"/api/events/simulate/subscription_aws_35?user_id={user_id}"
        self.assertEqual(self.client.post(url).status_code, 401)
        self.assertEqual(self.client.post(url, headers=stranger).status_code, 403)
        self.assertEqual(self.client.post(url, headers=owner).status_code, 200)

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
        with mock.patch.object(settings, "FRONTEND_URL", "https://belo.example.com"):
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


if __name__ == "__main__":
    unittest.main()
