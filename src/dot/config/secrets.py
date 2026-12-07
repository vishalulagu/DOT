from collections.abc import Callable
from sys import platform

from keyring.backend import KeyringBackend
from keyring.errors import KeyringError
from pydantic import SecretStr

from dot.platform.windows import credential_backend


class CredentialUnavailable(RuntimeError):
    pass


class Secrets:
    service = "DOT.Desktop"

    def __init__(self, backend: KeyringBackend | None = None) -> None:
        if backend is None:
            if platform != "win32":
                raise CredentialUnavailable("Credential storage requires Windows.")
            backend = self._access(credential_backend)
        self.backend = backend

    @staticmethod
    def _access[T](operation: Callable[[], T]) -> T:
        try:
            return operation()
        except (KeyringError, OSError, RuntimeError, ImportError):
            raise CredentialUnavailable(
                "Windows credential storage is unavailable."
            ) from None

    def read(self, account: str) -> SecretStr | None:
        value = self._access(lambda: self.backend.get_password(self.service, account))
        return SecretStr(value) if value is not None else None

    def write(self, account: str, value: SecretStr) -> None:
        self._access(
            lambda: self.backend.set_password(
                self.service, account, value.get_secret_value()
            )
        )

    def remove(self, account: str) -> None:
        self._access(lambda: self.backend.delete_password(self.service, account))
