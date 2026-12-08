"""The openssl CLI calls of the album export and of photo fetches with a pwd (RULES R22). List args, no shell.

shortcut: the AES keys of `enc` are on openssl's argument list (visible to processes in the add-on container, never
logged); `enc` has no raw-key file option. Move to a Python AES if the stdlib ever has one or a dependency is allowed.
"""
import base64
import hashlib
import shutil
import subprocess


class CipherError(Exception):
    pass


class OpensslUnavailable(CipherError):
    """openssl missing or did not run (a timeout, a fork failure): says nothing about the data; try again later."""


def openssl_path():
    return shutil.which("openssl")


def _openssl(args, data=b""):
    exe = openssl_path()
    if exe is None:
        raise OpensslUnavailable("openssl not installed")
    try:
        r = subprocess.run([exe, *args], input=data, capture_output=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired):
        raise OpensslUnavailable(f"openssl {args[0]} did not run") from None
    if r.returncode != 0:
        raise CipherError(f"openssl {args[0]} failed")
    return r.stdout


def _md5hex(text):
    return hashlib.md5(text.encode()).hexdigest()


def ecb_decrypt(data, pwd):
    """fds_hook.sh:84 reversed: `-pass pass:PWD -nosalt -md md5` gives key MD5(pwd) (one round, no salt)."""
    return _openssl(["enc", "-d", "-aes-128-ecb", "-K", _md5hex(pwd)], data)


def cbc_decrypt(data, secret, iv_hex):
    """fmgr.sh:23-31 / fds_hook.sh:69-77 reversed: key = the 32 ASCII bytes of md5hex(secret); iv_hex: album_iv."""
    return _openssl(["enc", "-d", "-aes-256-cbc", "-K", _md5hex(secret).encode().hex(), "-iv", iv_hex], data)


def new_rsa_key():
    # the vendor app sends RSA-1024 (docs/VIDEO.md §6); the robot's reply buffer size is unknown
    return _openssl(["genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:1024"])


def public_b64(key_file):
    """Base64 (one line) of the SubjectPublicKeyInfo DER: the form convertToPEM wraps in BEGIN/END PUBLIC KEY."""
    return base64.b64encode(_openssl(["pkey", "-in", str(key_file), "-pubout", "-outform", "DER"])).decode()


def rsa_decrypt(key_file, data):
    """OAEP only: the robot's rsa_encrypt uses RSA_public_encrypt padding 4 (pinned)."""
    return _openssl(["pkeyutl", "-decrypt", "-inkey", str(key_file), "-pkeyopt", "rsa_padding_mode:oaep"], data)
