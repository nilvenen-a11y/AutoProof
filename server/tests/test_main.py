import base64
import hashlib
import hmac
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch, AsyncMock

import main
from fastapi import HTTPException


class AutoProofValidationTests(unittest.TestCase):
    def test_vin_normalization(self):
        req = main.CheckRequest(vin="xw8zzz61zjg000000")
        self.assertEqual(main.validate_identifier(req), ("VIN", "XW8ZZZ61ZJG000000"))

    def test_russian_plate_normalization(self):
        req = main.CheckRequest(plate="а123вс 77")
        self.assertEqual(main.validate_identifier(req), ("GRZ", "А123ВС77"))

    def test_invalid_vin_rejected(self):
        with self.assertRaises(HTTPException) as ctx:
            main.validate_identifier(main.CheckRequest(vin="IOQ12345678901234"))
        self.assertEqual(ctx.exception.status_code, 422)

    def test_invalid_plate_rejected(self):
        with self.assertRaises(HTTPException) as ctx:
            main.validate_identifier(main.CheckRequest(plate="ABC123"))
        self.assertEqual(ctx.exception.status_code, 422)

    def test_both_identifiers_rejected(self):
        with self.assertRaises(ValueError):
            main.CheckRequest(vin="XW8ZZZ61ZJG000000", plate="А123ВС77")

    def test_plate_only_endpoint_does_not_require_vin(self):
        import asyncio
        result = asyncio.run(main.free_check_plate("а123вс 77"))
        self.assertEqual(result["plate"], "А123ВС77")
        self.assertFalse(result["vin_required"])
        self.assertFalse(result["automatic_data_available"])
        ids = {item["id"] for item in result["sources"]}
        self.assertIn("gosuslugi", ids)
        self.assertIn("auto_ru", ids)
        self.assertIn("avtovincod_api", ids)
        self.assertIn("taxi_registry_api", ids)
        self.assertEqual(result["paid_plate_api_candidates"], ["avtovincod_api", "taxi_registry_api"])

    def test_plate_only_endpoint_rejects_invalid_plate(self):
        import asyncio
        with self.assertRaises(HTTPException) as ctx:
            asyncio.run(main.free_check_plate("ABC123"))
        self.assertEqual(ctx.exception.status_code, 422)

    def test_plate_accidents_uses_plate_and_auto_resolves_vin(self):
        import asyncio
        async def fake_request(path, params, timeout=90.0):
            if path == "europrotocol":
                self.assertEqual(params, {"plate": "А123ВС77"})
                return {"success": 1, "found": 1, "items": [{"date": "2024-01-02"}]}
            if path == "gos2vin":
                return {"success": 1, "vin": "XW8ZZZ61ZJG000000"}
            if path == "accidents":
                self.assertEqual(params, {"vin": "XW8ZZZ61ZJG000000"})
                return {"success": 1, "found": 2, "records": [{"date": "2020-01-01"}]}
            raise AssertionError(path)
        with patch.object(main, "AVC_TOKEN", "test-token"), patch.object(main, "avc_request", side_effect=fake_request):
            result = asyncio.run(main.plate_accidents("а123вс 77"))
        self.assertTrue(result["vin_resolved_automatically"])
        self.assertEqual(result["accidents_archive"]["data"]["found"], 2)
        self.assertEqual(result["europrotocol"]["data"]["found"], 1)

    def test_plate_accidents_requires_avc_token(self):
        import asyncio
        with patch.object(main, "AVC_TOKEN", ""):
            with self.assertRaises(HTTPException) as ctx:
                asyncio.run(main.plate_accidents("А123ВС77"))
        self.assertEqual(ctx.exception.status_code, 503)


    def test_avtovincod_plate_data_uses_plate_directly_for_each_method(self):
        import asyncio
        calls = []
        async def fake_request(path, params, timeout=90.0):
            calls.append((path, params))
            return {"success": 1, "found": 0, "billing": {"charged": 0, "currency": "RUB"}}
        with patch.object(main, "AVC_TOKEN", "test-token"), patch.object(main, "avc_request", side_effect=fake_request):
            result = asyncio.run(main.plate_data("а123вс 77"))
        self.assertEqual(result["plate"], "А123ВС77")
        self.assertEqual({path for path, _ in calls}, {"brief", "osago", "probeg", "taxi", "sharing", "nomerogram"})
        self.assertTrue(all(params == {"plate": "А123ВС77"} for _, params in calls))
        self.assertEqual(result["billing"]["charged_total"], 0)

    def test_avtovincod_plate_data_requires_token(self):
        import asyncio
        with patch.object(main, "AVC_TOKEN", ""):
            with self.assertRaises(HTTPException) as ctx:
                asyncio.run(main.plate_data("А123ВС77"))
        self.assertEqual(ctx.exception.status_code, 503)

    def test_plate_offers_calls_provider_with_plate(self):
        import asyncio
        async def fake_request(path, params, timeout=90.0):
            self.assertEqual(path, "offers")
            self.assertEqual(params, {"plate": "А123ВС77"})
            return {"success": 1, "found": 1, "offers": [{"url": "https://example.com/ad/1", "price": 1200000}]}
        with patch.object(main, "AVC_TOKEN", "test-token"), patch.object(main, "avc_request", side_effect=fake_request):
            result = asyncio.run(main.plate_offers("а123вс 77"))
        self.assertEqual(result["status"], "found")
        self.assertEqual(result["data"]["found"], 1)
        self.assertIn("исходное объявление", result["notice"])

    def test_plate_offers_requires_token(self):
        import asyncio
        with patch.object(main, "AVC_TOKEN", ""):
            with self.assertRaises(HTTPException) as ctx:
                asyncio.run(main.plate_offers("А123ВС77"))
        self.assertEqual(ctx.exception.status_code, 503)

    def test_provider_token_matches_documented_algorithm(self):
        with patch.object(main, "UID", "test_user@test_domain"), \
             patch.object(main, "PASSWORD", "123"), \
             patch.object(main, "TOKEN_TTL", 999999999):
            token = main.provider_token(now=1483634723)
        decoded = base64.b64decode(token.removeprefix("AR-REST ")).decode()
        pass_hash = base64.b64encode(hashlib.md5(b"123").digest()).decode()
        salted_hash = base64.b64encode(
            hashlib.md5(f"1483634723:999999999:{pass_hash}".encode()).digest()
        ).decode()
        expected = f"test_user@test_domain:1483634723:999999999:{salted_hash}"
        self.assertEqual(decoded, expected)

    def test_owner_contact_is_encrypted_and_found_only_after_opt_in(self):
        from cryptography.fernet import Fernet
        import asyncio
        with tempfile.TemporaryDirectory() as td, \
             patch.object(main, "CONTACTS_DB", td + "/contacts.db"), \
             patch.object(main, "CONTACTS_ENCRYPTION_KEY", Fernet.generate_key().decode()), \
             patch.object(main, "CONTACTS_HASH_KEY", "test-hash-secret"):
            main._save_owner_contact("а123вс 77", "+79991234567", "telegram", "tg-user-1")
            request = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))
            result = asyncio.run(main.lookup_owner_contact("А123ВС77", request))
            self.assertTrue(result["found"])
            self.assertEqual(result["phone"], "+79991234567")
            self.assertEqual(result["channel"], "telegram")
            self.assertEqual(result["association_status"], "self_declared")
            with main._db_session() as conn:
                stored = conn.execute("SELECT phone_enc FROM owner_contacts").fetchone()[0]
            self.assertNotIn("79991234567", stored)

    def test_owner_contact_revoke_hides_phone(self):
        from cryptography.fernet import Fernet
        import asyncio
        with tempfile.TemporaryDirectory() as td, \
             patch.object(main, "CONTACTS_DB", td + "/contacts.db"), \
             patch.object(main, "CONTACTS_ENCRYPTION_KEY", Fernet.generate_key().decode()), \
             patch.object(main, "CONTACTS_HASH_KEY", "test-hash-secret"):
            main._save_owner_contact("А123ВС77", "+79991234567", "whatsapp", "wa-user-1")
            self.assertEqual(main._revoke_contacts("whatsapp", "wa-user-1"), 1)
            request = SimpleNamespace(client=SimpleNamespace(host="127.0.0.2"))
            result = asyncio.run(main.lookup_owner_contact("А123ВС77", request))
            self.assertFalse(result["found"])

    def test_owner_contact_rejects_duplicate_plate_from_different_user(self):
        from cryptography.fernet import Fernet
        with tempfile.TemporaryDirectory() as td, \
             patch.object(main, "CONTACTS_DB", td + "/contacts.db"), \
             patch.object(main, "CONTACTS_ENCRYPTION_KEY", Fernet.generate_key().decode()), \
             patch.object(main, "CONTACTS_HASH_KEY", "test-hash-secret"):
            main._save_owner_contact("А123ВС77", "+79991234567", "telegram", "owner-1")
            with self.assertRaises(HTTPException) as ctx:
                main._save_owner_contact("А123ВС77", "+79997654321", "whatsapp", "owner-2")
            self.assertEqual(ctx.exception.status_code, 409)

    def test_telegram_opt_in_webhook_registers_and_revoke_contact(self):
        from cryptography.fernet import Fernet
        from fastapi.testclient import TestClient
        import asyncio
        with tempfile.TemporaryDirectory() as td, \
             patch.object(main, "CONTACTS_DB", td + "/contacts.db"), \
             patch.object(main, "CONTACTS_ENCRYPTION_KEY", Fernet.generate_key().decode()), \
             patch.object(main, "CONTACTS_HASH_KEY", "test-hash-secret"), \
             patch.object(main, "TELEGRAM_BOT_TOKEN", "bot-token"), \
             patch.object(main, "TELEGRAM_WEBHOOK_SECRET", "webhook-secret"), \
             patch.object(main, "_telegram_send", new=AsyncMock()):
            client = TestClient(main.app)
            headers = {"X-Telegram-Bot-Api-Secret-Token": "webhook-secret"}
            contact_update = {"message": {"chat": {"id": 101, "type": "private"}, "from": {"id": 101}, "contact": {"user_id": 101, "phone_number": "+79991234567"}}}
            self.assertEqual(client.post("/api/v1/integrations/telegram/webhook", headers=headers, json=contact_update).status_code, 200)
            consent_update = {"message": {"chat": {"id": 101, "type": "private"}, "from": {"id": 101}, "text": "/consent yes"}}
            self.assertEqual(client.post("/api/v1/integrations/telegram/webhook", headers=headers, json=consent_update).status_code, 200)
            plate_update = {"message": {"chat": {"id": 101, "type": "private"}, "from": {"id": 101}, "text": "А123ВС77"}}
            self.assertEqual(client.post("/api/v1/integrations/telegram/webhook", headers=headers, json=plate_update).status_code, 200)
            found = client.get("/api/v1/contacts/А123ВС77").json()
            self.assertTrue(found["found"])
            self.assertEqual(found["phone"], "+79991234567")
            revoke_update = {"message": {"chat": {"id": 101, "type": "private"}, "from": {"id": 101}, "text": "/revoke"}}
            client.post("/api/v1/integrations/telegram/webhook", headers=headers, json=revoke_update)
            self.assertFalse(client.get("/api/v1/contacts/А123ВС77").json()["found"])

    def test_whatsapp_opt_in_webhook_uses_inbound_number_and_stop_revokes(self):
        import json
        from cryptography.fernet import Fernet
        from fastapi.testclient import TestClient
        with tempfile.TemporaryDirectory() as td, \
             patch.object(main, "CONTACTS_DB", td + "/contacts.db"), \
             patch.object(main, "CONTACTS_ENCRYPTION_KEY", Fernet.generate_key().decode()), \
             patch.object(main, "CONTACTS_HASH_KEY", "test-hash-secret"), \
             patch.object(main, "WHATSAPP_APP_SECRET", "meta-app-secret"), \
             patch.object(main, "WHATSAPP_PHONE_NUMBER_ID", "555"), \
             patch.object(main, "_whatsapp_send", new=AsyncMock()):
            client = TestClient(main.app)
            payload = {"entry": [{"changes": [{"value": {"metadata": {"phone_number_id": "555"}, "messages": [{"from": "79991234567", "type": "text", "text": {"body": "ДА А123ВС77"}}]}}]}]}
            raw = json.dumps(payload, ensure_ascii=False).encode()
            signature = "sha256=" + hmac.new(b"meta-app-secret", raw, hashlib.sha256).hexdigest()
            headers = {"X-Hub-Signature-256": signature, "Content-Type": "application/json"}
            self.assertEqual(client.post("/api/v1/integrations/whatsapp/webhook", content=raw, headers=headers).status_code, 200)
            found = client.get("/api/v1/contacts/А123ВС77").json()
            self.assertTrue(found["found"])
            self.assertEqual(found["phone"], "+79991234567")
            stop_payload = {"entry": [{"changes": [{"value": {"metadata": {"phone_number_id": "555"}, "messages": [{"from": "79991234567", "type": "text", "text": {"body": "STOP"}}]}}]}]}
            stop_raw = json.dumps(stop_payload, ensure_ascii=False).encode()
            stop_sig = "sha256=" + hmac.new(b"meta-app-secret", stop_raw, hashlib.sha256).hexdigest()
            client.post("/api/v1/integrations/whatsapp/webhook", content=stop_raw, headers={"X-Hub-Signature-256": stop_sig, "Content-Type": "application/json"})
            self.assertFalse(client.get("/api/v1/contacts/А123ВС77").json()["found"])


if __name__ == "__main__":
    unittest.main()
