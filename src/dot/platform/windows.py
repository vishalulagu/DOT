from keyring.backend import KeyringBackend


def credential_backend() -> KeyringBackend:
    from keyring.backends.Windows import WinVaultKeyring

    return WinVaultKeyring()
