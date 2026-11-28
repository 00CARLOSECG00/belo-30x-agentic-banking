"""Shared test setup: runs offline and in memory, whatever backend/.env contains."""

from __future__ import annotations

import os
import secrets
import sys
import unittest
from pathlib import Path
from unittest import mock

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
    "FRONTEND_BASE_URL": "http://localhost:3000",
    # Blank mail settings: tests must never send a real email.
    "EMAILJS_SERVICE_ID": "",
    "EMAILJS_TEMPLATE_ID": "",
    "EMAILJS_PUBLIC_KEY": "",
    "EMAILJS_PRIVATE_KEY": "",
    "MAGIC_LINK_TTL_MINUTES": 30,
    "MOCK_MODE": True,
    "DRY_RUN": True,
    "APP_SECRET_KEY": secrets.token_hex(24),
}
# Environment variables win over backend/.env if the app is first imported here.
os.environ.update({name: str(value) for name, value in ISOLATED.items()})
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from app import main  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.db import session  # noqa: E402
from app.db.session import memory_store  # noqa: E402
from app.mcp_belo.services.executor import ExecutorService  # noqa: E402
from app.mcp_belo.services.router import RoutingService  # noqa: E402
from app.notifications import telegram  # noqa: E402

PIN = secrets.token_hex(4)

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


class ApiCase(unittest.TestCase):
    def setUp(self):
        memory_store.clear()
        telegram._grants.clear()
        self.client = TestClient(main.app)
        self.owners: dict[str, dict[str, str]] = {}

    def account(self, tag: str = "$ana") -> tuple[str, dict[str, str]]:
        response = self.client.post(
            "/api/auth/register",
            json={"belotag": tag, "email": f"{tag[1:]}@example.test", "password": PIN},
        )
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        return body["user"]["id"], {"Authorization": f"Bearer {body['access_token']}"}

    def event(
        self,
        user_id: str,
        headers: dict[str, str],
        amount="40",
        merchant="Tienda Nueva",
        source="USER_PROMPT",
        recurring=False,
    ):
        response = self.client.post(
            "/api/events/process",
            headers=headers,
            json={
                "user_id": user_id,
                "source": source,
                "raw_payload": {
                    "event_type": "PAYMENT",
                    "amount": amount,
                    "from_currency": "USDT",
                    "to_currency": "USDT",
                    "merchant_or_target": merchant,
                    "is_recurring": recurring,
                },
            },
        )
        if response.status_code == 200:
            self.owners[response.json()["proposal"]["id"]] = headers
        return response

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
        response = self.client.get(
            f"/api/proposals/{proposal_id}/audit", headers=self.owners[proposal_id]
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()
