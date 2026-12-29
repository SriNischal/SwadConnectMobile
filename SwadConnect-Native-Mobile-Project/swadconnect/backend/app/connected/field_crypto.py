"""Authenticated encryption for private fields. Key is never generated implicitly."""
import base64
import binascii
import os
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.exceptions import InvalidTag
from fastapi import HTTPException
from .scale_config import enabled

def key():
    value=os.getenv("SWAD_FIELD_ENCRYPTION_KEY","").strip()
    if not value:return None
    try:
        decoded=base64.b64decode(value,altchars=b"-_",validate=True)
        if len(decoded)!=32:raise ValueError()
        return decoded
    except (ValueError,binascii.Error):
        raise RuntimeError("SWAD_FIELD_ENCRYPTION_KEY must be a URL-safe base64-encoded 32-byte key") from None

def seal(data,aad):
    k=key()
    if k is None:raise HTTPException(503,"Private field encryption is not configured")
    nonce=os.urandom(12)
    return nonce+AESGCM(k).encrypt(nonce,data,aad.encode())

def unseal(data,aad):
    k=key()
    if k is None:raise HTTPException(503,"Private field encryption key unavailable")
    raw=bytes(data)
    try:return AESGCM(k).decrypt(raw[:12],raw[12:],aad.encode())
    except (InvalidTag,ValueError):raise HTTPException(503,"Private field cannot be decrypted. Contact support.") from None

def document_aad(restaurant_id,kind):
    return f"swad:private-document:v1:{restaurant_id}:{kind}"

def encrypt_document(data,restaurant_id,kind):
    if key() is None and not enabled("SWAD_REQUIRE_DOCUMENT_ENCRYPTION"):return data,False
    return seal(data,document_aad(restaurant_id,kind)),True

def decrypt_document(data,encrypted,restaurant_id,kind):
    if encrypted:return unseal(data,document_aad(restaurant_id,kind))
    if enabled("SWAD_REQUIRE_DOCUMENT_ENCRYPTION"):raise HTTPException(503,"Legacy document requires encryption migration")
    return bytes(data)
