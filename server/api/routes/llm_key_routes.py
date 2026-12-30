# GET    /user/llm-keys                         — saved keys status, multi-key entries, token usage & quota.
# PUT    /user/llm-keys/{provider}              — verify, encrypt and replace primary Gemini or Groq key.
# DELETE /user/llm-keys/{provider}              — remove all keys for a provider.
# POST   /user/llm-keys/{provider}/entries      — verify, encrypt and add an additional named key.
# PATCH  /user/llm-keys/{provider}/entries/{id} — rename, toggle active/primary, or set daily token limit.
# DELETE /user/llm-keys/{provider}/entries/{id} — remove a specific saved key.
#
# Called by the Next.js proxy at aura/app/api/settings/llm-keys/. Keys are used by
# pipeline/inference_router.py ahead of the platform keys (Gemini first).
import logging
import threading
import time
from collections import defaultdict, deque

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, Field

from api.auth import Identity, require_identity
from pipeline.inference_router import InferenceRouter
from pipeline.campus_pulse import enabled as pulse_enabled
from pipeline.llm_context import own_key_count
from pipeline.rate_limiter import daily_limit, peek_remaining
from pipeline.user_llm_keys import (
    PROVIDERS,
    InvalidKeyFormat,
    KeyLimitReached,
    VaultNotConfigured,
    add_key_entry,
    delete_key,
    delete_key_entry,
    get_status,
    get_usage_summary,
    list_key_entries,
    load_keys,
    normalize_key,
    save_key,
    update_key_entry,
    vault_configured,
)

router = APIRouter(prefix="/user/llm-keys", tags=["llm-keys"])
logger = logging.getLogger(__name__)

# Saving a key makes the server call the provider with it, so cap attempts per user:
# without this the endpoint doubles as a free key-checking oracle.
_WINDOW_S = 600
_MAX_ATTEMPTS = 10
_attempts: dict[str, deque] = defaultdict(deque)
_attempts_lock = threading.Lock()


class SaveKeyBody(BaseModel, extra="forbid"):
    apiKey: str = Field(..., min_length=16, max_length=512)
    label: str | None = Field(default=None, max_length=48)
    dailyTokenLimit: int | None = Field(default=None, ge=0, le=1_000_000_000)


class UpdateKeyEntryBody(BaseModel, extra="forbid"):
    label: str | None = Field(default=None, max_length=48)
    isActive: bool | None = None
    isPrimary: bool | None = None
    dailyTokenLimit: int | None = Field(default=None, ge=0, le=1_000_000_000)
    clearDailyLimit: bool = False


def _require_member(identity: Identity) -> None:
    # Guests only have an anonymous cookie id, which is too weak an anchor for a
    # stored credential.
    if identity.role == "guest":
        raise HTTPException(status_code=403, detail="Sign in to save your own API key.")


def _check_provider(provider: str) -> None:
    if provider not in PROVIDERS:
        raise HTTPException(status_code=404, detail="Unknown provider.")


def _rate_limit(erp_id: str) -> None:
    now = time.monotonic()
    with _attempts_lock:
        window = _attempts[erp_id]
        while window and now - window[0] > _WINDOW_S:
            window.popleft()
        if len(window) >= _MAX_ATTEMPTS:
            raise HTTPException(
                status_code=429,
                detail="Too many attempts. Please wait a few minutes and try again.",
                headers={"Retry-After": str(_WINDOW_S)},
            )
        window.append(now)


def _quota(identity: Identity) -> dict | None:
    """Today's limit and what is left of it, computed exactly as chat_routes does
    (same bucket key, same own-key test) so the UI can never disagree with the
    server. None if it can't be worked out; the key list is still useful."""
    try:
        keys = load_keys(identity.erp_id)
        if keys is not None and keys.load_failed and not keys:
            return None
        own_keys = own_key_count(keys)
        return {
            "limit": daily_limit(identity.role, own_keys),
            "remaining": peek_remaining(identity.email or identity.erp_id, identity.role, own_keys),
            "ownKey": own_keys > 0,
            # Both tiers, so the UI can say "add a key to go from 3 to 20" from the
            # server's own numbers instead of hard-coding them.
            **({"campusPulse": True} if pulse_enabled() and identity.role == "student" else {}),
            "limits": {
                "noKey": daily_limit(identity.role),
                "ownKey": daily_limit(identity.role, 1),
                "nextKey": daily_limit(identity.role, own_keys + 1),
            },
        }
    except Exception as exc:
        logger.warning("[llm-keys] quota lookup failed: %s", type(exc).__name__)
        return None


def _payload(identity: Identity) -> dict:
    try:
        keys = get_status(identity.erp_id)
        entries = list_key_entries(identity.erp_id)
        usage = get_usage_summary(entries)
    except Exception as exc:
        logger.error("[llm-keys] status lookup failed: %s", type(exc).__name__)
        raise HTTPException(status_code=500, detail="Could not load your API key settings.")
    return {
        "keys": keys,
        "entries": entries,
        "usage": usage,
        "quota": _quota(identity),
        # Tells the UI whether chat works without the user's own key.
        "platformFallback": InferenceRouter.is_configured(),
        "storageReady": vault_configured(),
    }


def _verified_key(provider: str, api_key: str, actor: str) -> tuple[str, bool | None, str]:
    """Check a submitted key's format and ask the provider about it."""
    _check_provider(provider)
    if not vault_configured():
        raise HTTPException(status_code=503, detail="Saving API keys is not enabled on this server.")
    try:
        key = normalize_key(provider, api_key)
    except InvalidKeyFormat as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    _rate_limit(actor)
    ok, detail = InferenceRouter.validate_key(provider, key)
    if ok is False:
        raise HTTPException(status_code=422, detail=detail)
    return key, ok, detail


def add_entry(owner: str, provider: str, body: SaveKeyBody, actor: str) -> dict:
    """Verify and store a key for `owner`. Returns the fields describing the save."""
    key, ok, detail = _verified_key(provider, body.apiKey, actor)
    try:
        entry_id = add_key_entry(owner, provider, key, label=body.label, daily_token_limit=body.dailyTokenLimit)
    except VaultNotConfigured:
        raise HTTPException(status_code=503, detail="Saving API keys is not enabled on this server.")
    except KeyLimitReached as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except InvalidKeyFormat as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except Exception as exc:
        logger.error("[llm-keys] add entry failed: %s", type(exc).__name__)
        raise HTTPException(status_code=500, detail="Could not save your API key.")
    # ok is None when the provider couldn't be reached: saved, but unverified.
    return {"verified": ok is True, "message": detail, "entryId": entry_id}


def update_entry(owner: str, provider: str, key_id: str, body: UpdateKeyEntryBody) -> None:
    _check_provider(provider)
    try:
        found = update_key_entry(
            owner,
            provider,
            key_id,
            label=body.label,
            is_active=body.isActive,
            is_primary=body.isPrimary,
            daily_token_limit=body.dailyTokenLimit,
            clear_daily_limit=body.clearDailyLimit,
        )
    except InvalidKeyFormat as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except Exception as exc:
        logger.error("[llm-keys] update entry failed: %s", type(exc).__name__)
        raise HTTPException(status_code=500, detail="Could not update this API key.")
    if not found:
        raise HTTPException(status_code=404, detail="API key not found.")


def delete_entry(owner: str, provider: str, key_id: str) -> None:
    _check_provider(provider)
    try:
        delete_key_entry(owner, provider, key_id)
    except InvalidKeyFormat as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except Exception as exc:
        logger.error("[llm-keys] delete entry failed: %s", type(exc).__name__)
        raise HTTPException(status_code=500, detail="Could not remove this API key.")


@router.get("")
def list_keys(identity: Identity = Depends(require_identity)):
    _require_member(identity)
    return _payload(identity)


@router.put("/{provider}")
def put_key(
    body: SaveKeyBody,
    provider: str = Path(..., min_length=1, max_length=16),
    identity: Identity = Depends(require_identity),
):
    _require_member(identity)
    key, ok, detail = _verified_key(provider, body.apiKey, identity.erp_id)
    try:
        save_key(
            identity.erp_id,
            provider,
            key,
            label=body.label,
            daily_token_limit=body.dailyTokenLimit,
        )
    except VaultNotConfigured:
        raise HTTPException(status_code=503, detail="Saving API keys is not enabled on this server.")
    except InvalidKeyFormat as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except Exception as exc:
        logger.error("[llm-keys] save failed: %s", type(exc).__name__)
        raise HTTPException(status_code=500, detail="Could not save your API key.")

    result = _payload(identity)
    # ok is None when the provider couldn't be reached: saved, but unverified.
    result["verified"] = ok is True
    result["message"] = detail
    return result


@router.post("/{provider}/entries")
def create_key_entry(
    body: SaveKeyBody,
    provider: str = Path(..., min_length=1, max_length=16),
    identity: Identity = Depends(require_identity),
):
    _require_member(identity)
    saved = add_entry(identity.erp_id, provider, body, actor=identity.erp_id)
    return {**_payload(identity), **saved}


@router.patch("/{provider}/entries/{key_id}")
def patch_key_entry(
    body: UpdateKeyEntryBody,
    provider: str = Path(..., min_length=1, max_length=16),
    key_id: str = Path(..., min_length=1, max_length=96),
    identity: Identity = Depends(require_identity),
):
    _require_member(identity)
    update_entry(identity.erp_id, provider, key_id, body)
    return _payload(identity)


@router.delete("/{provider}/entries/{key_id}")
def remove_key_entry(
    provider: str = Path(..., min_length=1, max_length=16),
    key_id: str = Path(..., min_length=1, max_length=96),
    identity: Identity = Depends(require_identity),
):
    _require_member(identity)
    delete_entry(identity.erp_id, provider, key_id)
    return _payload(identity)


@router.delete("/{provider}")
def remove_key(
    provider: str = Path(..., min_length=1, max_length=16),
    identity: Identity = Depends(require_identity),
):
    _require_member(identity)
    _check_provider(provider)
    try:
        delete_key(identity.erp_id, provider)
    except Exception as exc:
        logger.error("[llm-keys] delete failed: %s", type(exc).__name__)
        raise HTTPException(status_code=500, detail="Could not remove your API key.")
    return _payload(identity)
