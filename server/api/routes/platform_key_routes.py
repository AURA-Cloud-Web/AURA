# Shared provider keys for guests and users without their own key (admin dashboard).
#
# GET    /admin/llm-keys                         — shared keys, usage and the daily question allowance.
# POST   /admin/llm-keys/{provider}/entries      — verify, encrypt and add a shared key.
# PATCH  /admin/llm-keys/{provider}/entries/{id} — rename, pause, reorder or set a daily token limit.
# DELETE /admin/llm-keys/{provider}/entries/{id} — remove a shared key.
import logging

from fastapi import APIRouter, Depends, HTTPException, Path

from api import admin_log
from api.auth import Identity
from api.routes.admin_routes import _require_admin
from api.routes.llm_key_routes import SaveKeyBody, UpdateKeyEntryBody, add_entry, delete_entry, update_entry
from pipeline import platform_llm_keys
from pipeline.inference_router import InferenceRouter
from pipeline.platform_llm_keys import PLATFORM_OWNER
from pipeline.rate_limiter import platform_quota
from pipeline.user_llm_keys import PROVIDERS, get_status, get_usage_summary, list_key_entries, vault_configured

router = APIRouter(prefix="/admin/llm-keys", tags=["admin"])
logger = logging.getLogger(__name__)

_PROVIDER = Path(..., min_length=1, max_length=16)
_KEY_ID = Path(..., min_length=1, max_length=96)


def _daily_questions() -> dict | None:
    try:
        return platform_quota()
    except Exception as exc:
        logger.warning("[platform-keys] question allowance lookup failed: %s", type(exc).__name__)
        return None


def _payload() -> dict:
    try:
        keys = get_status(PLATFORM_OWNER)
        entries = list_key_entries(PLATFORM_OWNER)
    except Exception as exc:
        logger.error("[platform-keys] status lookup failed: %s", type(exc).__name__)
        raise HTTPException(status_code=500, detail="Could not load the shared API keys.")
    return {
        "keys": keys,
        "entries": entries,
        "usage": get_usage_summary(entries),
        "quota": None,
        "platformFallback": InferenceRouter.is_configured(),
        "storageReady": vault_configured(),
        "platform": {
            "serverKeys": {p: InferenceRouter.environment_key_count(p) for p in PROVIDERS},
            "dailyQuestions": _daily_questions(),
        },
    }


def _changed(admin: Identity, action: str, provider: str, key_id: str) -> dict:
    admin_log.record(admin.erp_id, f"{action} shared key", provider, key_id)
    platform_llm_keys.reload()
    return _payload()


@router.get("")
def list_platform_keys(admin: Identity = Depends(_require_admin)):
    return _payload()


@router.post("/{provider}/entries")
def add_platform_key(body: SaveKeyBody, provider: str = _PROVIDER, admin: Identity = Depends(_require_admin)):
    saved = add_entry(PLATFORM_OWNER, provider, body, actor=admin.erp_id)
    return {**_changed(admin, "added", provider, saved["entryId"]), **saved}


@router.patch("/{provider}/entries/{key_id}")
def update_platform_key(
    body: UpdateKeyEntryBody,
    provider: str = _PROVIDER,
    key_id: str = _KEY_ID,
    admin: Identity = Depends(_require_admin),
):
    update_entry(PLATFORM_OWNER, provider, key_id, body)
    return _changed(admin, "updated", provider, key_id)


@router.delete("/{provider}/entries/{key_id}")
def remove_platform_key(
    provider: str = _PROVIDER, key_id: str = _KEY_ID, admin: Identity = Depends(_require_admin),
):
    delete_entry(PLATFORM_OWNER, provider, key_id)
    return _changed(admin, "removed", provider, key_id)
