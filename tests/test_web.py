import json

import pytest
from fastapi.testclient import TestClient

from tfor.main import app, parse_filters


def test_core_pages_render() -> None:
    with TestClient(app) as client:
        for path, heading in (
            ("/", "运行概览"),
            ("/accounts", "Telegram 账号"),
            ("/rules", "转发规则"),
            ("/logs", "处理日志"),
            ("/settings", "系统设置"),
        ):
            response = client.get(path)
            assert response.status_code == 200
            assert heading in response.text

        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"
        assert health.json()["database"]["ok"] is True
        assert health.json()["runtime"]["deferred_worker_running"] == 1


def test_filter_parser_rejects_invalid_regex() -> None:
    raw = json.dumps(
        [{"kind": "blacklist", "field": "text", "match_mode": "regex", "values": "[invalid"}]
    )

    with pytest.raises(ValueError, match="正则表达式无效"):
        parse_filters(raw)


def test_filter_parser_rejects_unknown_step_options() -> None:
    raw = json.dumps(
        [{"kind": "unknown", "field": "text", "match_mode": "contains", "values": "value"}]
    )

    with pytest.raises(ValueError, match="过滤类型无效"):
        parse_filters(raw)


def test_create_and_update_rule_routes_validate_and_persist(monkeypatch: pytest.MonkeyPatch) -> None:
    import tfor.main as main_module

    async def fake_resolve_chat(account_id: int, chat_id: int) -> dict[str, object]:
        return {"id": chat_id, "name": f"Chat {chat_id}", "type": "channel"}

    monkeypatch.setattr(main_module.manager, "resolve_chat", fake_resolve_chat)

    with TestClient(app) as client:
        account_id = main_module.db.create_account("WebTest", "+100", 123, "hash")
        form = {
            "name": "Initial Rule",
            "account_id": str(account_id),
            "source_chat_id": "-10010",
            "target_chat_id": "-10020",
            "send_mode": "auto",
            "delay_seconds": "5",
            "allowed_media": ["photo", "invalid_type"],
            "captioned_media_only": "true",
            "enabled": "true",
            "filters_json": json.dumps(
                [{"kind": "blacklist", "field": "text", "match_mode": "contains", "values": "spam", "enabled": True}]
            ),
        }

        created = client.post("/rules", data=form, follow_redirects=False)
        assert created.status_code == 303
        assert created.headers["location"].startswith("/rules?message=")
        saved_rules = main_module.db.rules(account_id)
        assert len(saved_rules) == 1
        rule_id = saved_rules[0]["id"]
        saved = main_module.db.rule(rule_id)
        assert saved["name"] == "Initial Rule"
        assert saved["allowed_media"] == ["photo"]
        assert saved["captioned_media_only"] == 1
        assert saved["enabled"] == 1
        assert len(saved["filters"]) == 1

        updated = client.post(
            f"/rules/{rule_id}",
            data={**form, "name": "Updated Rule", "send_mode": "copy", "delay_seconds": "0", "enabled": "false"},
            follow_redirects=False,
        )
        assert updated.status_code == 303
        assert updated.headers["location"].startswith("/rules?message=")
        reloaded = main_module.db.rule(rule_id)
        assert reloaded["name"] == "Updated Rule"
        assert reloaded["send_mode"] == "copy"
        assert reloaded["enabled"] == 0

        invalid = client.post(
            f"/rules/{rule_id}",
            data={**form, "delay_seconds": "-1"},
            follow_redirects=False,
        )
        assert invalid.status_code == 303
        assert invalid.headers["location"].startswith(f"/rules/{rule_id}/edit?error=")


def test_rule_route_redirects_malformed_filters_json(monkeypatch: pytest.MonkeyPatch) -> None:
    import tfor.main as main_module

    async def fake_resolve_chat(account_id: int, chat_id: int) -> dict[str, object]:
        return {"id": chat_id, "name": f"Chat {chat_id}", "type": "channel"}

    monkeypatch.setattr(main_module.manager, "resolve_chat", fake_resolve_chat)

    with TestClient(app) as client:
        account_id = main_module.db.create_account("JsonTest", "+100", 123, "hash")
        response = client.post(
            "/rules",
            data={
                "name": "Broken filters",
                "account_id": str(account_id),
                "source_chat_id": "-10010",
                "target_chat_id": "-10020",
                "send_mode": "auto",
                "delay_seconds": "0",
                "allowed_media": ["photo"],
                "enabled": "true",
                "filters_json": "{",
            },
            follow_redirects=False,
        )

        assert response.status_code == 303
        assert response.headers["location"].startswith("/rules/new?error=")
        assert main_module.db.rules(account_id) == []
