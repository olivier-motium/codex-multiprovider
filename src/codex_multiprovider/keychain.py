from __future__ import annotations

import ctypes
import platform
import sys

SERVICE = "dev.codex-multiprovider.openrouter"
ACCOUNT = "default"
_UTF8 = 0x08000100
_ERR_SEC_DUPLICATE_ITEM = -25299
_ERR_SEC_ITEM_NOT_FOUND = -25300


class KeychainError(RuntimeError):
    pass


class _Frameworks:
    def __init__(self) -> None:
        if platform.system() != "Darwin":
            raise KeychainError("macOS Keychain is available only on macOS")
        self.core = ctypes.CDLL(
            "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
        )
        self.security = ctypes.CDLL(
            "/System/Library/Frameworks/Security.framework/Security"
        )

        self.core.CFStringCreateWithCString.argtypes = [
            ctypes.c_void_p,
            ctypes.c_char_p,
            ctypes.c_uint32,
        ]
        self.core.CFStringCreateWithCString.restype = ctypes.c_void_p
        self.core.CFDataCreate.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_ubyte),
            ctypes.c_long,
        ]
        self.core.CFDataCreate.restype = ctypes.c_void_p
        self.core.CFDictionaryCreate.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.c_long,
            ctypes.c_void_p,
            ctypes.c_void_p,
        ]
        self.core.CFDictionaryCreate.restype = ctypes.c_void_p
        self.core.CFDataGetLength.argtypes = [ctypes.c_void_p]
        self.core.CFDataGetLength.restype = ctypes.c_long
        self.core.CFDataGetBytePtr.argtypes = [ctypes.c_void_p]
        self.core.CFDataGetBytePtr.restype = ctypes.POINTER(ctypes.c_ubyte)
        self.core.CFGetTypeID.argtypes = [ctypes.c_void_p]
        self.core.CFGetTypeID.restype = ctypes.c_ulong
        self.core.CFDataGetTypeID.restype = ctypes.c_ulong
        self.core.CFRelease.argtypes = [ctypes.c_void_p]

        self.security.SecItemAdd.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        self.security.SecItemAdd.restype = ctypes.c_int32
        self.security.SecItemUpdate.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        self.security.SecItemUpdate.restype = ctypes.c_int32
        self.security.SecItemCopyMatching.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        self.security.SecItemCopyMatching.restype = ctypes.c_int32
        self.security.SecItemDelete.argtypes = [ctypes.c_void_p]
        self.security.SecItemDelete.restype = ctypes.c_int32

    def constant(self, library: ctypes.CDLL, name: str) -> int:
        value = ctypes.c_void_p.in_dll(library, name).value
        if value is None:
            raise KeychainError(f"Keychain constant is unavailable: {name}")
        return value

    def string(self, value: str) -> int:
        reference = self.core.CFStringCreateWithCString(None, value.encode(), _UTF8)
        if not reference:
            raise KeychainError("could not allocate a Keychain string")
        return reference

    def data(self, value: bytes) -> int:
        buffer = (ctypes.c_ubyte * len(value)).from_buffer_copy(value)
        reference = self.core.CFDataCreate(None, buffer, len(value))
        if not reference:
            raise KeychainError("could not allocate Keychain data")
        return reference

    def dictionary(self, entries: list[tuple[int, int]]) -> int:
        keys = (ctypes.c_void_p * len(entries))(*(key for key, _ in entries))
        values = (ctypes.c_void_p * len(entries))(*(value for _, value in entries))
        reference = self.core.CFDictionaryCreate(
            None, keys, values, len(entries), None, None
        )
        if not reference:
            raise KeychainError("could not allocate a Keychain query")
        return reference

    def release(self, *references: int | None) -> None:
        for reference in references:
            if reference:
                self.core.CFRelease(reference)


def store_openrouter_credential(credential: str) -> None:
    _validate(credential)
    frameworks = _Frameworks()
    service = frameworks.string(SERVICE)
    account = frameworks.string(ACCOUNT)
    secret = frameworks.data(credential.encode())
    query = attributes = add = None
    try:
        base = _base_entries(frameworks, service, account)
        query = frameworks.dictionary(base)
        attributes = frameworks.dictionary(
            [(frameworks.constant(frameworks.security, "kSecValueData"), secret)]
        )
        add = frameworks.dictionary(
            [*base, (frameworks.constant(frameworks.security, "kSecValueData"), secret)]
        )
        status = frameworks.security.SecItemAdd(add, None)
        if status == _ERR_SEC_DUPLICATE_ITEM:
            status = frameworks.security.SecItemUpdate(query, attributes)
        if status != 0:
            raise KeychainError(f"could not store OpenRouter credential in Keychain ({status})")
    finally:
        frameworks.release(add, attributes, query, secret, account, service)


def load_openrouter_credential() -> str:
    frameworks = _Frameworks()
    service = frameworks.string(SERVICE)
    account = frameworks.string(ACCOUNT)
    query = None
    result = ctypes.c_void_p()
    try:
        entries = _base_entries(frameworks, service, account)
        entries.extend(
            [
                (
                    frameworks.constant(frameworks.security, "kSecReturnData"),
                    frameworks.constant(frameworks.core, "kCFBooleanTrue"),
                ),
                (
                    frameworks.constant(frameworks.security, "kSecMatchLimit"),
                    frameworks.constant(frameworks.security, "kSecMatchLimitOne"),
                ),
            ]
        )
        query = frameworks.dictionary(entries)
        status = frameworks.security.SecItemCopyMatching(query, ctypes.byref(result))
        if status == _ERR_SEC_ITEM_NOT_FOUND:
            raise KeychainError("OpenRouter credential is not stored in Keychain")
        if status != 0 or not result.value:
            raise KeychainError(f"could not read OpenRouter credential from Keychain ({status})")
        if frameworks.core.CFGetTypeID(result.value) != frameworks.core.CFDataGetTypeID():
            raise KeychainError("OpenRouter Keychain item has an unexpected type")
        length = frameworks.core.CFDataGetLength(result.value)
        pointer = frameworks.core.CFDataGetBytePtr(result.value)
        credential = ctypes.string_at(pointer, length).decode()
        _validate(credential)
        return credential
    except UnicodeDecodeError as error:
        raise KeychainError("OpenRouter Keychain item is not UTF-8") from error
    finally:
        frameworks.release(result.value, query, account, service)


def delete_openrouter_credential() -> bool:
    frameworks = _Frameworks()
    service = frameworks.string(SERVICE)
    account = frameworks.string(ACCOUNT)
    query = None
    try:
        query = frameworks.dictionary(_base_entries(frameworks, service, account))
        status = frameworks.security.SecItemDelete(query)
        if status == _ERR_SEC_ITEM_NOT_FOUND:
            return False
        if status != 0:
            raise KeychainError(f"could not delete OpenRouter credential from Keychain ({status})")
        return True
    finally:
        frameworks.release(query, account, service)


def _base_entries(frameworks: _Frameworks, service: int, account: int) -> list[tuple[int, int]]:
    return [
        (
            frameworks.constant(frameworks.security, "kSecClass"),
            frameworks.constant(frameworks.security, "kSecClassGenericPassword"),
        ),
        (frameworks.constant(frameworks.security, "kSecAttrService"), service),
        (frameworks.constant(frameworks.security, "kSecAttrAccount"), account),
    ]


def _validate(credential: str) -> None:
    if not credential or "\n" in credential or "\r" in credential or len(credential) > 4096:
        raise KeychainError("OpenRouter credential has an invalid shape")


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments != ["get"]:
        print("Keychain helper expects exactly: get", file=sys.stderr)
        return 2
    try:
        credential = load_openrouter_credential()
    except KeychainError as error:
        print(f"Keychain helper failed: {error}", file=sys.stderr)
        return 1
    print(credential)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
