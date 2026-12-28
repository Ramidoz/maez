"""Real consultation boundary with a temporary grant and a recording transport."""
from unittest.mock import Mock

import pytest

from core.self_dev import frontier_advisor as advisor


@pytest.fixture
def transport(tmp_path, monkeypatch):
    for key in ("MAEZ_HOME", "MAEZ_CONFIG", "MAEZ_DATA", "MAEZ_CACHE"):
        monkeypatch.setenv(key, str(tmp_path))
    monkeypatch.setenv("MAEZ_FRONTIER_CONSULT_ENABLED", "1")
    monkeypatch.setenv("MAEZ_FRONTIER_ALLOWANCE_DB", str(tmp_path / "ledger"))
    ledger = advisor.FrontierAllowance()
    ledger.provision("codex")
    reserve = Mock(wraps=ledger.reserve)
    monkeypatch.setattr(ledger, "reserve", reserve)
    monkeypatch.setattr(advisor, "FrontierAllowance", lambda: ledger)
    send = Mock(return_value=("external advice", "gpt-5.4"))
    monkeypatch.setattr(advisor, "_request", send)
    return reserve, send


def assert_blocked(transport, field, text):
    params = {"subject_kind": "code_self_dev", "question": "Explain this error", field: text}
    receipt = advisor.consult(**params)
    assert (receipt["status"], receipt["reason"]) == ("authority_refused", "privacy_blocked")
    assert text not in str(receipt)
    reserve, send = transport
    reserve.assert_not_called()
    send.assert_not_called()


@pytest.mark.parametrize("field", ["question", "context"])
@pytest.mark.parametrize("text", [
    pytest.param("AWS_SECRET_ACCESS_KEY=wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", id="aws-env"),
    pytest.param("aws_secret_access_key: short", id="aws-yaml"),
    pytest.param("private_key=8f14e45fceea167a", id="private-key"),
    pytest.param("passphrase: correct-horse", id="passphrase"),
    pytest.param("client_secret: abc", id="client-secret"),
    pytest.param("eyJabcdefgh.eyJabcdefgh.signature", id="jwt"),
    pytest.param("tvly-fakevalue", id="tavily"),
    pytest.param("glpat-fakevalue", id="gitlab"),
    pytest.param("pwd=short", id="pwd"),
    pytest.param("access_key: short", id="access-key"),
    "clientSecret: abc", "dbPassword=short", "serviceAccessKey: short",
    "def f(token: str\n    = 'abc'):", "sk-example", "ghp_fixture", "gho_fixture", "AKIAEXAMPLE", "bearer abc123",
    "authorization: Bearer sample", "ＤＢ＿ＰＷＤ%253A%2520abc", "SERVICE_API_KEY: sample",
    "def f(token: str = 'sample'):", "client_secret: Optional[str] = 'abc'",
    'client_secret: "str"', "private_key: str-value", '{"client_secret": "abc"}',
])
def test_block_credentials_before_reservation(transport, field, text):
    assert_blocked(transport, field, text)


@pytest.mark.parametrize("source", ["yaml", "sqlite"])
@pytest.mark.parametrize("field", ["question", "context"])
def test_registered_person_still_blocked_after_decoding(tmp_path, transport, field, source):
    from core.memory.entity_index import EntityIndex

    if source == "yaml":
        (tmp_path / "entity_aliases.local.yaml").write_text(
            "entities:\n  - canonical_name: Fixture Name\n    kind: person\n    aliases: [Kei Satō]\n")
    else:
        with EntityIndex(tmp_path / "memory" / "entity_index.db") as index:
            index.upsert_entity("Fixture Name", kind="person", aliases=["Kei Satō"])
    assert_blocked(transport, field, "Ｋｅｉ%2520Ｓａｔ%C5%8D")


@pytest.mark.parametrize("text", [
    "How do bearer tokens work?", "In Python, what is a coroutine?",
    "Does Python cache small integers?", "Compare Raft and Paxos", "Docker Compose",
    "Visual Studio Code", "Fix TypeError in daemon/maez_daemon.py",
    "def f(token: str)", "client_secret: Optional[str]",
])
def test_technical_text_reaches_chosen_adapter(transport, text):
    reserve, send = transport
    params = (dict(subject_kind="code_self_dev", question="Explain this signature", context=text)
              if ":" in text else dict(subject_kind="public_topic", question=text))
    assert advisor.consult(**params)["status"] == "results"
    reserve.assert_called_once()
    send.assert_called_once()
    assert send.call_args.args[0] == "codex" and text in send.call_args.args[1]
