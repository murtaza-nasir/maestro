from fastapi import APIRouter, Depends, HTTPException, status, Request, Response
from sqlalchemy.orm import Session
from typing import Dict, Any, Optional
import copy
import json
import re
import httpx
from urllib.parse import urljoin

from database import crud
from database.database import get_db
from auth.dependencies import get_current_user_from_cookie
from api import schemas
from database.models import User
from utils.url_guard import validate_outbound_url, UnsafeURLError, POLICY_PRIVATE_OK

router = APIRouter()

# --- Secret masking -------------------------------------------------------------------------
# API keys are never sent back to the browser in full. GET returns "••••" + the last 4
# characters; on save, a value that still starts with the mask means "unchanged" and is
# replaced by the stored key (also when the UI copies a masked key into another field).

API_KEY_MASK = "••••"  # "••••"
_SEARCH_KEY_FIELDS = ("tavily_api_key", "linkup_api_key", "jina_api_key")


def mask_api_key(value):
    if not value or not isinstance(value, str):
        return value
    return API_KEY_MASK + (value[-4:] if len(value) >= 12 else "")


def is_masked_api_key(value) -> bool:
    return isinstance(value, str) and value.startswith(API_KEY_MASK)


def _iter_api_key_fields(settings: Dict[str, Any]):
    """Yield (container, field, path) for every API-key field in a settings dict."""
    if not isinstance(settings, dict):
        return
    ai = settings.get("ai_endpoints") or {}
    if isinstance(ai, dict):
        for group in ("providers", "advanced_models"):
            for name, cfg in (ai.get(group) or {}).items():
                if isinstance(cfg, dict) and "api_key" in cfg:
                    yield cfg, "api_key", ("ai_endpoints", group, name, "api_key")
    search = settings.get("search") or {}
    if isinstance(search, dict):
        for field in _SEARCH_KEY_FIELDS:
            if field in search:
                yield search, field, ("search", field)


def _get_path(data, path):
    for part in path:
        if not isinstance(data, dict):
            return None
        data = data.get(part)
    return data


def _stored_keys_by_mask(stored_settings) -> Dict[str, str]:
    by_mask = {}
    for container, field, _ in _iter_api_key_fields(stored_settings or {}):
        value = container.get(field)
        if value and isinstance(value, str) and not is_masked_api_key(value):
            by_mask.setdefault(mask_api_key(value), value)
    return by_mask


def mask_settings_secrets(settings: Dict[str, Any]) -> Dict[str, Any]:
    """Return a deep copy of ``settings`` with every API key masked."""
    masked = copy.deepcopy(settings or {})
    for container, field, _ in _iter_api_key_fields(masked):
        container[field] = mask_api_key(container.get(field))
    return masked


def restore_masked_secrets(new_settings: Dict[str, Any], stored_settings: Dict[str, Any]) -> Dict[str, Any]:
    """Replace masked API keys in ``new_settings`` (in place) with the stored real values."""
    stored_settings = stored_settings or {}
    by_mask = _stored_keys_by_mask(stored_settings)
    for container, field, path in _iter_api_key_fields(new_settings):
        value = container.get(field)
        if not is_masked_api_key(value):
            continue
        same_path = _get_path(stored_settings, path)
        if same_path and mask_api_key(same_path) == value:
            container[field] = same_path
        elif value in by_mask:
            container[field] = by_mask[value]
        else:
            container[field] = same_path or None
    return new_settings


def resolve_api_key(api_key: Optional[str], provider: Optional[str], stored_settings) -> Optional[str]:
    """Turn a masked key sent back by the UI into the stored key (for test-connection / models)."""
    if not is_masked_api_key(api_key):
        return api_key
    stored_settings = stored_settings or {}
    provider_key = _get_path(stored_settings, ("ai_endpoints", "providers", provider or "", "api_key"))
    if provider_key and mask_api_key(provider_key) == api_key:
        return provider_key
    by_mask = _stored_keys_by_mask(stored_settings)
    if api_key in by_mask:
        return by_mask[api_key]
    raise HTTPException(status_code=400, detail="The saved API key could not be found. Please re-enter it.")


# --- Outbound URL checks ------------------------------------------------------------------

def _check_outbound_url(url: str, allow_unresolvable: bool = False) -> None:
    """
    Reject URLs pointing at link-local/metadata addresses or Maestro's own containers.
    Private/LAN and localhost targets stay allowed (local LLMs, SearXNG).
    """
    try:
        validate_outbound_url(url, POLICY_PRIVATE_OK)
    except UnsafeURLError as e:
        if allow_unresolvable and str(e).startswith("Could not resolve host"):
            # Saving settings for a host this server cannot resolve right now (offline install,
            # provider not in use) is harmless; the URL is checked again before every fetch.
            return
        raise HTTPException(status_code=400, detail=f"URL not allowed: {e}")


def _validate_settings_urls(settings_dict: Dict[str, Any]) -> None:
    ai = settings_dict.get("ai_endpoints") or {}
    urls = []
    for group in ("providers", "advanced_models"):
        for cfg in (ai.get(group) or {}).values():
            if isinstance(cfg, dict) and cfg.get("base_url"):
                urls.append(normalize_base_url(cfg["base_url"]))
    search = settings_dict.get("search") or {}
    if isinstance(search, dict) and search.get("searxng_base_url"):
        urls.append(normalize_base_url(search["searxng_base_url"]))
    for url in urls:
        _check_outbound_url(url, allow_unresolvable=True)


_TAG_RE = re.compile(r"<[^>]*>")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]+")


def _summarize_upstream_error(response: httpx.Response, limit: int = 200) -> str:
    """Short, plain-text summary of an upstream error body (no raw HTML, truncated)."""
    text = ""
    try:
        data = response.json()
        if isinstance(data, dict):
            err = data.get("error")
            if isinstance(err, dict):
                text = str(err.get("message") or "")
            elif err:
                text = str(err)
            text = text or str(data.get("message") or data.get("detail") or "")
    except (ValueError, json.JSONDecodeError):
        body = response.text or ""
        if not body.lstrip().startswith("<"):
            text = body
    text = _CTRL_RE.sub(" ", _TAG_RE.sub("", text))
    text = " ".join(text.split())
    return text[:limit] + ("..." if len(text) > limit else "")


def _upstream_http_error(prefix: str, response: httpx.Response) -> HTTPException:
    code = response.status_code
    summary = _summarize_upstream_error(response)
    detail = f"{prefix}: the endpoint returned HTTP {code}" + (f" ({summary})" if summary else "")
    # Pass client errors through (the UI shows e.g. 401 as "bad API key"); anything else is a bad gateway
    return HTTPException(status_code=code if 400 <= code < 500 else 502, detail=detail)

def normalize_base_url(url: str) -> str:
    """Normalize a base URL by adding http:// if missing and ensuring trailing slash."""
    if not url:
        return url
    
    # Strip whitespace
    url = url.strip()
    
    # Add http:// if no protocol is specified
    if not url.startswith(('http://', 'https://')):
        # If it looks like a local IP or localhost, use http, otherwise https
        if any(x in url for x in ['localhost', '127.0.0.1', '192.168.', '10.', '172.']):
            url = f'http://{url}'
        else:
            url = f'https://{url}'
    
    # Ensure trailing slash for base URLs
    if not url.endswith('/'):
        url = f'{url}/'
    
    return url

class SettingsUpdate(schemas.BaseModel):
    settings: schemas.GlobalUserSettings

@router.get("/me/settings", response_model=schemas.GlobalUserSettings)
def get_user_settings(current_user: User = Depends(get_current_user_from_cookie)):
    """Get current user's settings (API keys are masked)"""
    # Work on a copy: the migration below must not mutate the ORM object's JSON in place
    settings_data = copy.deepcopy(current_user.settings or {})
    ai_endpoints_data = settings_data.get("ai_endpoints", {})
    
    # Migration logic: Convert old format to new unified format
    if ai_endpoints_data and "models" in ai_endpoints_data and "advanced_models" not in ai_endpoints_data:
        # Old format detected - migrate to new format
        old_models = ai_endpoints_data.get("models", {})
        providers = ai_endpoints_data.get("providers", {})
        
        # Find the enabled provider
        enabled_provider = None
        for provider_name, config in providers.items():
            if config.get("enabled", False):
                enabled_provider = provider_name
                break
        
        if not enabled_provider:
            enabled_provider = "openrouter"  # Default fallback
        
        # Get provider config
        provider_config = providers.get(enabled_provider, {})
        base_url = provider_config.get("base_url") or (
            "https://openrouter.ai/api/v1/" if enabled_provider == "openrouter" else
            "https://api.openai.com/v1/" if enabled_provider == "openai" else
            ""
        )
        
        # Create advanced_models from old models
        advanced_models = {}
        for model_type in ["fast", "mid", "intelligent", "verifier"]:
            model_name = old_models.get(model_type, "openai/gpt-4o-mini")
            advanced_models[model_type] = {
                "provider": enabled_provider,
                "api_key": provider_config.get("api_key"),
                "base_url": base_url,
                "model_name": model_name
            }
        
        ai_endpoints_data["advanced_models"] = advanced_models
        # Remove old models field
        ai_endpoints_data.pop("models", None)
    
    # Ensure advanced_models exists with empty structure - user must configure
    if "advanced_models" not in ai_endpoints_data:
        ai_endpoints_data["advanced_models"] = {
            "fast": {
                "provider": None,
                "api_key": None,
                "base_url": None,
                "model_name": None
            },
            "mid": {
                "provider": None, 
                "api_key": None,
                "base_url": None,
                "model_name": None
            },
            "intelligent": {
                "provider": None,
                "api_key": None,
                "base_url": None,
                "model_name": None
            },
            "verifier": {
                "provider": None,
                "api_key": None,
                "base_url": None,
                "model_name": None
            }
        }
    
    # Ensure we always have a valid ai_endpoints structure
    if not ai_endpoints_data:
        ai_endpoints_data = {}
    
    # Ensure providers exists
    if "providers" not in ai_endpoints_data:
        ai_endpoints_data["providers"] = {
            "openrouter": {"enabled": True, "api_key": None, "base_url": "https://openrouter.ai/api/v1/"},
            "openai": {"enabled": False, "api_key": None, "base_url": "https://api.openai.com/v1/"},
            "custom": {"enabled": False, "api_key": None, "base_url": None}
        }
    
    # Ensure advanced_models is never None - provide empty structure requiring user configuration
    if "advanced_models" not in ai_endpoints_data or ai_endpoints_data["advanced_models"] is None:
        ai_endpoints_data["advanced_models"] = {
            "fast": {
                "provider": None,
                "api_key": None,
                "base_url": None,
                "model_name": None
            },
            "mid": {
                "provider": None, 
                "api_key": None,
                "base_url": None,
                "model_name": None
            },
            "intelligent": {
                "provider": None,
                "api_key": None,
                "base_url": None,
                "model_name": None
            },
            "verifier": {
                "provider": None,
                "api_key": None,
                "base_url": None,
                "model_name": None
            }
        }
    
    masked = mask_settings_secrets({"ai_endpoints": ai_endpoints_data, "search": settings_data.get("search")})
    return schemas.GlobalUserSettings(
        ai_endpoints=masked["ai_endpoints"],
        search=masked["search"],
        web_fetch=settings_data.get("web_fetch"),
        research_parameters=settings_data.get("research_parameters"),
        writing_settings=settings_data.get("writing_settings"),
        appearance=schemas.AppearanceSettings(
            theme=current_user.theme,
            color_scheme=current_user.color_scheme
        )
    )

@router.put("/me/settings", response_model=schemas.GlobalUserSettings)
def update_user_settings(
    settings_update: SettingsUpdate,
    current_user: User = Depends(get_current_user_from_cookie),
    db: Session = Depends(get_db)
):
    """Update current user's settings"""
    settings_dict = settings_update.settings.dict(exclude_unset=True)
    
    # Separate appearance settings from other settings
    appearance_settings = settings_dict.pop("appearance", None)

    # Masked API keys coming back from the UI mean "keep the stored key"
    restore_masked_secrets(settings_dict, current_user.settings or {})
    # Reject endpoint URLs that point at metadata services or Maestro's own containers
    _validate_settings_urls(settings_dict)
    
    # Update the main settings JSON blob
    if settings_dict:
        updated_user = crud.update_user_settings(db, current_user.id, settings_dict)
        if not updated_user:
            raise HTTPException(status_code=500, detail="Failed to update user settings")
    else:
        updated_user = current_user

    # Update appearance settings directly on the user model
    if appearance_settings:
        updated_user = crud.update_user_appearance(db, current_user.id, schemas.AppearanceSettings(**appearance_settings))
        if not updated_user:
            raise HTTPException(status_code=500, detail="Failed to update appearance settings")

    return get_user_settings(updated_user)

@router.get("/me/profile", response_model=schemas.UserProfile)
def get_user_profile(current_user: User = Depends(get_current_user_from_cookie)):
    """Get current user's profile"""
    return {
        "full_name": current_user.full_name,
        "location": current_user.location,
        "job_title": current_user.job_title,
    }

@router.put("/me/profile", response_model=schemas.UserProfile)
def update_user_profile(
    profile_update: schemas.UserProfileUpdate,
    current_user: User = Depends(get_current_user_from_cookie),
    db: Session = Depends(get_db)
):
    """Update current user's profile"""
    updated_user = crud.update_user_profile(db, current_user.id, profile_update)
    
    if not updated_user:
        raise HTTPException(status_code=500, detail="Failed to update user profile")
    
    return {
        "full_name": updated_user.full_name,
        "location": updated_user.location,
        "job_title": updated_user.job_title,
    }

@router.post("/me/settings/test-connection")
async def test_ai_connection(
    connection_config: Dict[str, Any],
    current_user: User = Depends(get_current_user_from_cookie)
):
    """Test AI endpoint connection"""
    try:
        provider = connection_config.get("provider", "openrouter")
        api_key = resolve_api_key(connection_config.get("api_key"), provider, current_user.settings)
        base_url = connection_config.get("base_url", "https://openrouter.ai/api/v1/")
        
        # Normalize base URL
        if base_url:
            base_url = normalize_base_url(base_url)
        
        # Validate base URL format
        if not base_url:
            raise HTTPException(status_code=400, detail="Base URL is required")
        
        if not (base_url.startswith("http://") or base_url.startswith("https://")):
            raise HTTPException(status_code=400, detail="Base URL must start with 'http://' or 'https://'")
        
        # For OpenRouter and OpenAI, API key is required (but not for custom)
        if provider in ["openrouter", "openai"] and not api_key:
            raise HTTPException(status_code=400, detail="API key is required for this provider")
        
        # Prepare headers - only add Authorization if we have an API key
        headers = {}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        
        # Test connection - use urljoin to properly handle path concatenation
        models_url = urljoin(base_url, "models")
        _check_outbound_url(models_url)
        async with httpx.AsyncClient(follow_redirects=False) as client:
            response = await client.get(
                models_url,
                headers=headers
            )
            if not response.is_success:
                raise _upstream_http_error("Connection failed", response)
            return {"success": True, "message": "Connection successful"}
            
    except HTTPException:
        raise
    except httpx.HTTPError as e:
        raise HTTPException(
            status_code=502,
            detail=f"Connection test failed: could not reach the endpoint ({type(e).__name__})"
        )
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Connection test failed: {str(e)[:200]}"
        )

@router.get("/me/settings/models")
async def get_available_models(
    provider: Optional[str] = None,
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
    current_user: User = Depends(get_current_user_from_cookie)
):
    """Get available models from configured AI provider"""
    try:
        # Get user settings
        settings = current_user.settings or {}
        ai_endpoints = settings.get("ai_endpoints", {})
        providers = ai_endpoints.get("providers", {})
        
        # Determine which provider to use
        target_provider = None
        provider_config = None
        
        if provider:
            # Use the specified provider if provided
            target_provider = provider
            if provider in providers:
                provider_config = providers[provider]
            else:
                # Use default config for the provider
                if provider == "openrouter":
                    provider_config = {"api_key": None, "base_url": "https://openrouter.ai/api/v1/"}
                elif provider == "openai":
                    provider_config = {"api_key": None, "base_url": "https://api.openai.com/v1/"}
                else:
                    provider_config = {"api_key": None, "base_url": ""}
        else:
            # Find the first enabled provider
            for provider_name, config in providers.items():
                if config.get("enabled", False):
                    target_provider = provider_name
                    provider_config = config
                    break
        
        if not target_provider or not provider_config:
            # Fallback to environment variables
            from ai_researcher.config import (
                FAST_LLM_PROVIDER, MID_LLM_PROVIDER, INTELLIGENT_LLM_PROVIDER,
                OPENROUTER_API_KEY, OPENROUTER_BASE_URL,
                LOCAL_LLM_API_KEY, LOCAL_LLM_BASE_URL
            )
            
            target_provider = FAST_LLM_PROVIDER
            provider_config = {
                "api_key": OPENROUTER_API_KEY if target_provider == "openrouter" else LOCAL_LLM_API_KEY,
                "base_url": OPENROUTER_BASE_URL if target_provider == "openrouter" else LOCAL_LLM_BASE_URL
            }
        
        # Override with query parameters if provided (for draft settings)
        if api_key:
            provider_config["api_key"] = resolve_api_key(api_key, target_provider, settings)
        if base_url:
            provider_config["base_url"] = normalize_base_url(base_url)
        
        # For advanced mode, check if we have API key from advanced_models
        if not provider_config.get("api_key"):
            advanced_models = ai_endpoints.get("advanced_models", {})
            # Try to get API key from any model using this provider
            for model_config in advanced_models.values():
                if model_config.get("provider") == target_provider and model_config.get("api_key"):
                    provider_config["api_key"] = model_config["api_key"]
                    if not provider_config.get("base_url"):
                        provider_config["base_url"] = model_config.get("base_url", "")
                    break
        
        # For OpenRouter and OpenAI, API key is required (but not for custom)
        if target_provider in ["openrouter", "openai"] and not provider_config.get("api_key"):
            raise HTTPException(status_code=400, detail=f"No API key configured for provider: {target_provider}")
        
        # Fetch models from provider
        final_base_url = provider_config.get("base_url", "https://openrouter.ai/api/v1/")
        final_api_key = provider_config.get("api_key")
        
        # Normalize base URL
        if final_base_url:
            final_base_url = normalize_base_url(final_base_url)
        
        # Validate base URL format
        if not final_base_url:
            raise HTTPException(status_code=400, detail="Base URL is required")
        
        if not (final_base_url.startswith("http://") or final_base_url.startswith("https://")):
            raise HTTPException(status_code=400, detail="Base URL must start with 'http://' or 'https://'")
        
        # Prepare headers - only add Authorization if we have an API key
        headers = {}
        if final_api_key:
            headers["Authorization"] = f"Bearer {final_api_key}"
        
        models_url = urljoin(final_base_url, "models")
        _check_outbound_url(models_url)
        async with httpx.AsyncClient(follow_redirects=False) as client:
            response = await client.get(
                models_url,
                headers=headers
            )
            if not response.is_success:
                raise _upstream_http_error("Failed to fetch models", response)
            models_data = response.json()
            
            # Extract model names
            if "data" in models_data:
                model_names = [model["id"] for model in models_data["data"]]
            else:
                model_names = []
            
            return {"provider": target_provider, "models": model_names}
            
    except HTTPException:
        raise
    except httpx.HTTPError as e:
        raise HTTPException(
            status_code=502,
            detail=f"Failed to fetch models: could not reach the endpoint ({type(e).__name__})"
        )
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to fetch models: {str(e)[:200]}"
        )
