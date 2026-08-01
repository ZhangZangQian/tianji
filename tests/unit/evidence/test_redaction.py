from tianji_ops_agent.evidence.redaction import Redactor


def test_redacts_nested_credentials_before_model_use() -> None:
    """Would fail if redaction left a keyed credential or URI password visible."""
    value = {
        "authorization": "Bearer abc123",
        "message": "DATABASE_URL=postgres://user:secret@db/prod",
        "safe": "pod restarted",
    }

    result = Redactor().redact(value)

    assert "abc123" not in result.text
    assert "secret" not in result.text
    assert "pod restarted" in result.text
    assert {item.kind for item in result.findings} == {"authorization", "connection_string"}
    assert {item.path for item in result.findings} == {"$.authorization", "$.message"}


def test_redaction_is_deterministic_and_never_records_secret_values() -> None:
    """Would fail if input ordering changed output or a finding retained a secret."""
    value = {"z": "Bearer live-token", "api_key": "super-secret", "a": "ready"}

    first = Redactor().redact(value)
    second = Redactor().redact({"a": "ready", "api_key": "super-secret", "z": "Bearer live-token"})

    assert first.text == second.text
    assert first.findings == second.findings
    assert "live-token" not in repr(first.findings)
    assert "super-secret" not in repr(first.findings)


def test_redaction_uses_a_stable_kind_for_a_key_with_multiple_sensitive_words() -> None:
    """Would fail if hash order changed the finding kind reported for one key."""
    result = Redactor().redact({"token_secret": "hidden"})

    assert result.findings[0].kind == "token"


def test_redaction_redacts_camel_case_sensitive_keys() -> None:
    """Would fail if an API credential stored under apiKey reached model input."""
    result = Redactor().redact({"apiKey": "sensitive-value"})

    assert "sensitive-value" not in result.text
    assert result.findings[0].kind == "api_key"
    assert result.findings[0].path == "$.apiKey"


def test_redaction_keeps_safe_words_that_only_contain_sensitive_substrings() -> None:
    """Would fail if benign names such as tokenizer were redacted as credentials."""
    value = {
        "tokenizer": "enabled",
        "secretary": "enabled",
        "passwordless": "enabled",
    }

    result = Redactor().redact(value)

    assert result.findings == ()
    assert "enabled" in result.text
