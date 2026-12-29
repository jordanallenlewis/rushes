"""The current OS user's private, local credential store.

Only the system APIs below. A configurable or file-based keyring may save secrets as plain text.
The caller supplies an opaque name bound to the hub and account. No secrets in arguments to
programs, environment variables, error messages or labels. A missing or locked store is normal.
"""

from __future__ import annotations

import ctypes as c
import sys
from ctypes import byref, c_char_p, c_int, c_uint32, c_void_p
from typing import Literal

Action = Literal["read", "write", "delete"]
LABEL = "Rushes account"


class Unavailable(Exception):
    """Storage is unavailable, locked or failed verification."""


def access(action: Action, name: str, value: str = "", *, unlock: bool = False) -> str:
    """Read returns an empty string for a missing entry. Delete is idempotent."""
    try:
        if sys.platform == "win32":
            return _windows(action, name, value)
        if sys.platform == "darwin":
            return _mac(action, name, value, unlock)
        if sys.platform.startswith("linux"):
            return _linux(action, name, value, unlock)
    except (AttributeError, OSError, ValueError, c.ArgumentError):
        pass
    raise Unavailable()


def _windows(action: Action, name: str, value: str) -> str:
    from ctypes import wintypes as w  # noqa: PLC0415

    class Credential(c.Structure):
        _fields_ = [
            ("flags", w.DWORD),
            ("kind", w.DWORD),
            ("target", w.LPWSTR),
            ("comment", w.LPWSTR),
            ("written", w.FILETIME),
            ("size", w.DWORD),
            ("data", c.POINTER(c.c_char)),
            ("persist", w.DWORD),
            ("count", w.DWORD),
            ("attributes", c_void_p),
            ("alias", w.LPWSTR),
            ("user", w.LPWSTR),
        ]

    api = c.WinDLL("Advapi32", use_last_error=True)  # ty: ignore[missing-attribute]  # Windows only
    last_error = c.get_last_error  # ty: ignore[missing-attribute]
    target = f"Rushes/{name}"
    generic = 1  # CRED_TYPE_GENERIC
    if action == "write":
        data = value.encode("ascii")
        # CRED_PERSIST_LOCAL_MACHINE. Never roam the credential with the user's profile.
        item = Credential(kind=generic, target=target, size=len(data), data=c.create_string_buffer(data), persist=2, user=LABEL)
        if not api.CredWriteW(byref(item), 0):
            raise Unavailable()
    elif action == "delete":
        if not api.CredDeleteW(target, generic, 0) and last_error() != 1168:  # ERROR_NOT_FOUND
            raise Unavailable()
    else:
        found = c.POINTER(Credential)()
        if api.CredReadW(target, generic, 0, byref(found)):
            try:
                return c.string_at(found.contents.data, found.contents.size).decode("ascii")
            finally:
                api.CredFree(found)
        if last_error() != 1168:
            raise Unavailable()
    return ""


def _mac(action: Action, name: str, value: str, unlock: bool) -> str:
    """Use the local default keychain alone. Do not ask macOS to unlock it while checking status."""
    api = c.CDLL("/System/Library/Frameworks/Security.framework/Security")
    cf = c.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    chain, status = c_void_p(), c_uint32()
    if api.SecKeychainCopyDefault(byref(chain)) or not chain:
        raise Unavailable()
    try:
        if api.SecKeychainGetStatus(chain, byref(status)):
            raise Unavailable()
        if not status.value & 1 and (not unlock or api.SecKeychainUnlock(chain, 0, None, False)):
            raise Unavailable()
        key = chain, len(LABEL), LABEL.encode(), len(name), name.encode()
        if action == "write":
            # Names are content addressed. A previous attempt can have added this same item.
            if api.SecKeychainAddGenericPassword(*key, len(value), value.encode(), None) not in (0, -25299):
                raise Unavailable()
            return ""
        size, data, item = c_uint32(), c_void_p(), c_void_p()
        result = api.SecKeychainFindGenericPassword(*key, byref(size), byref(data), byref(item))
        if result == -25300:  # errSecItemNotFound
            return ""
        if result:
            raise Unavailable()
        try:
            if action == "read":
                return c.string_at(data, size.value).decode("ascii")
            if api.SecKeychainItemDelete(item):
                raise Unavailable()
            return ""
        finally:
            api.SecKeychainItemFreeContent(None, data)
            cf.CFRelease(item)
    finally:
        cf.CFRelease(chain)


def _linux(action: Action, name: str, value: str, unlock: bool) -> str:
    """libsecret talks to the desktop's Secret Service. Require a default collection."""
    api = c.CDLL("libsecret-1.so.0")
    api.secret_service_get_sync.restype = c_void_p
    service = c_void_p(api.secret_service_get_sync(0, None, None))
    if not service:
        raise Unavailable()
    try:
        api.secret_collection_for_alias_sync.restype = c_void_p
        collection = c_void_p(api.secret_collection_for_alias_sync(service, b"default", 0, None, None))
        if not collection:
            raise Unavailable()
        try:
            if not unlock and api.secret_collection_get_locked(collection):
                raise Unavailable()
        finally:
            api.g_object_unref(collection)
    finally:
        api.g_object_unref(service)

    api.secret_schema_new.restype = c_void_p
    api.secret_schema_new.argtypes = [c_char_p, c_int]
    schema = c_void_p(api.secret_schema_new(b"cloud.rushes.Account", 0, b"reference", 0, None))
    if not schema:
        raise Unavailable()
    error = c_void_p()
    args = None, byref(error), b"reference", name.encode(), None
    try:
        if action == "read":
            api.secret_password_lookup_sync.restype = c_void_p
            api.secret_password_lookup_sync.argtypes = [c_void_p, c_void_p, c_void_p]
            data = c_void_p(api.secret_password_lookup_sync(schema, *args))
            if data:
                try:
                    return c.string_at(data).decode("ascii")
                finally:
                    api.secret_password_free(data)
        elif action == "write":
            api.secret_password_store_sync.argtypes = [c_void_p, c_char_p, c_char_p, c_char_p, c_void_p, c_void_p]
            if not api.secret_password_store_sync(schema, None, LABEL.encode(), value.encode(), *args):
                raise Unavailable()
        else:
            api.secret_password_clear_sync.argtypes = [c_void_p, c_void_p, c_void_p]
            api.secret_password_clear_sync(schema, *args)
        if error:
            raise Unavailable()
        return ""
    finally:
        if error:
            api.g_error_free(error)
        api.secret_schema_unref(schema)
