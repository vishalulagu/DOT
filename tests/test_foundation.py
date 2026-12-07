import logging
from pathlib import Path
from unittest.mock import Mock

import pytest
from keyring.backends.fail import Keyring
from keyring.errors import KeyringError
from pydantic import SecretStr

from dot.config.secrets import CredentialUnavailable, Secrets
from dot.config.settings import InvalidSettings, Settings, load, save
from dot.core.logs import EventFormatter


def test_settings_round_trip_and_reject_unknown_fields(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    assert not load(path).reduce_motion
    save(path, Settings(reduce_motion=True))
    assert load(path).reduce_motion
    invalid = '{"api_key":"unexpected"}'
    path.write_text(invalid)
    with pytest.raises(InvalidSettings) as error:
        load(path)
    assert path.read_text() == invalid
    assert "unexpected" not in str(error.value)


def test_secret_operations_and_storage_failure() -> None:
    backend = Mock(spec=Keyring)
    secrets = Secrets(backend)
    secrets.write("primary", SecretStr("sentinel-secret"))
    backend.set_password.assert_called_once_with(
        Secrets.service, "primary", "sentinel-secret"
    )
    backend.get_password.return_value = "sentinel-secret"
    assert secrets.read("primary") == SecretStr("sentinel-secret")
    secrets.remove("primary")
    backend.delete_password.assert_called_once_with(Secrets.service, "primary")
    backend.get_password.side_effect = KeyringError("sentinel-secret")
    with pytest.raises(CredentialUnavailable) as error:
        secrets.read("primary")
    assert "sentinel-secret" not in str(error.value)


def test_log_formatter_drops_sensitive_payloads() -> None:
    record = logging.LogRecord(
        "dot", logging.ERROR, "", 0, "api key %s", ("sentinel",), None
    )
    result = EventFormatter().format(record)
    assert "redacted" in result and "sentinel" not in result
