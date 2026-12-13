import logging
import os
import sys
from typing import Dict, Any, Optional

from ai_researcher.user_context import get_user_settings

logger = logging.getLogger(__name__)

# The running app's context manager. Set it with register_context_manager() at startup;
# otherwise it is discovered from api.missions (which creates the instance the app uses).
_registered_context_manager: Optional[Any] = None


def register_context_manager(context_manager: Any) -> None:
    """Tells dynamic_config which context manager holds the live mission contexts."""
    global _registered_context_manager
    _registered_context_manager = context_manager


def _get_context_manager() -> Optional[Any]:
    """Returns the app's context manager, or None if it isn't available (yet)."""
    if _registered_context_manager is not None:
        return _registered_context_manager
    # api.missions.initialize_ai_components() stores the live instance in its module global.
    # Look it up only if the module is already loaded to avoid import cycles.
    missions_module = sys.modules.get("api.missions")
    if missions_module is not None:
        return getattr(missions_module, "context_manager", None)
    return None


# --- Helper function to get mission-specific settings ---
def _get_mission_settings(mission_id: Optional[str]) -> Optional[Dict[str, Any]]:
    if not mission_id:
        return None
    try:
        context_mgr = _get_context_manager()
        if context_mgr:
            mission_context = context_mgr.get_mission_context(mission_id)
            if mission_context and mission_context.metadata:
                # Try multiple possible locations for settings
                # 1. First check for research_params (primary location)
                research_params = mission_context.metadata.get("research_params")
                if research_params:
                    return research_params
                # 2. Check comprehensive_settings -> research_params
                comprehensive = mission_context.metadata.get("comprehensive_settings", {})
                if comprehensive and "research_params" in comprehensive:
                    return comprehensive["research_params"]
                # 3. Fall back to mission_settings for backward compatibility
                return mission_context.metadata.get("mission_settings")
    except Exception as e:
        logger.warning(f"Could not read mission-specific settings for mission {mission_id}: {e}", exc_info=True)
    return None

# --- Generic Setting Getter ---
def get_setting_with_fallback(
    setting_key: str,
    default_value: Any,
    setting_type: type = str,
    mission_id: Optional[str] = None
) -> Any:
    # 1. Check for mission-specific override
    mission_settings = _get_mission_settings(mission_id)
    if mission_settings and setting_key in mission_settings:
        return mission_settings[setting_key]

    # 2. Check for user-level setting
    user_settings = get_user_settings()
    if user_settings:
        user_value = user_settings.get("research_parameters", {}).get(setting_key)
        if user_value is not None:
            return user_value

    # 3. Fallback to environment variable (via os.getenv) and then default
    env_value = os.getenv(setting_key.upper())
    if env_value is not None:
        try:
            if setting_type == bool:
                return env_value.lower() in ['true', '1', 'yes', 'on']
            return setting_type(env_value)
        except (ValueError, TypeError):
            return default_value
            
    return default_value

# --- Re-implemented Getter Functions ---
def get_initial_research_max_depth(mission_id: Optional[str] = None) -> int:
    return get_setting_with_fallback("initial_research_max_depth", 2, int, mission_id)

def get_initial_research_max_questions(mission_id: Optional[str] = None) -> int:
    return get_setting_with_fallback("initial_research_max_questions", 10, int, mission_id)

def get_structured_research_rounds(mission_id: Optional[str] = None) -> int:
    return get_setting_with_fallback("structured_research_rounds", 2, int, mission_id)

def get_writing_passes(mission_id: Optional[str] = None) -> int:
    return get_setting_with_fallback("writing_passes", 3, int, mission_id)
def get_max_suggestions_per_batch(mission_id: Optional[str] = None) -> int:
    """
    Get max parent sections to process per batch for subsection suggestions during outline revision.
    Returns -1 for unlimited (process all suggestions in one batch), otherwise a positive integer.
    Default: 3 parent sections per batch.
    """
    return get_setting_with_fallback("max_suggestions_per_batch", 3, int, mission_id)

def get_writing_mode_doc_results(mission_id: Optional[str] = None) -> int:
    """Get number of document results for writing mode searches."""
    return get_setting_with_fallback("writing_mode_doc_results", 5, int, mission_id)

def get_writing_mode_web_results(mission_id: Optional[str] = None) -> int:
    """Get number of web results for writing mode searches."""
    return get_setting_with_fallback("writing_mode_web_results", 5, int, mission_id)

def get_initial_exploration_doc_results(mission_id: Optional[str] = None) -> int:
    return get_setting_with_fallback("initial_exploration_doc_results", 5, int, mission_id)

def get_initial_exploration_web_results(mission_id: Optional[str] = None) -> int:
    return get_setting_with_fallback("initial_exploration_web_results", 2, int, mission_id)

def get_main_research_doc_results(mission_id: Optional[str] = None) -> int:
    return get_setting_with_fallback("main_research_doc_results", 5, int, mission_id)

def get_main_research_web_results(mission_id: Optional[str] = None) -> int:
    return get_setting_with_fallback("main_research_web_results", 5, int, mission_id)

def get_thought_pad_context_limit(mission_id: Optional[str] = None) -> int:
    return get_setting_with_fallback("thought_pad_context_limit", 10, int, mission_id)

def get_max_notes_for_assignment_reranking(mission_id: Optional[str] = None) -> int:
    return get_setting_with_fallback("max_notes_for_assignment_reranking", 80, int, mission_id)

def get_max_concurrent_requests(mission_id: Optional[str] = None) -> int:
    # Get the user's configured value with default of 10
    user_value = get_setting_with_fallback("max_concurrent_requests", 10, int, mission_id)
    # Ensure minimum of 10 concurrent requests to prevent deadlocks
    return max(10, user_value)

def get_skip_final_replanning(mission_id: Optional[str] = None) -> bool:
    return get_setting_with_fallback("skip_final_replanning", False, bool, mission_id)

# --- Advanced Research Loop Configuration ---
def get_max_research_cycles_per_section(mission_id: Optional[str] = None) -> int:
    return get_setting_with_fallback("max_research_cycles_per_section", 2, int, mission_id)  # Default is 2 to match UI

def get_max_total_iterations(mission_id: Optional[str] = None) -> int:
    return get_setting_with_fallback("max_total_iterations", 40, int, mission_id)

def get_max_total_depth(mission_id: Optional[str] = None) -> int:
    return get_setting_with_fallback("max_total_depth", 2, int, mission_id)

# --- Note Assignment Configuration ---
def get_min_notes_per_section_assignment(mission_id: Optional[str] = None) -> int:
    return get_setting_with_fallback("min_notes_per_section_assignment", 5, int, mission_id)

def get_max_notes_per_section_assignment(mission_id: Optional[str] = None) -> int:
    return get_setting_with_fallback("max_notes_per_section_assignment", 40, int, mission_id)

# --- Content Processing Limits ---
def get_max_planning_context_chars(mission_id: Optional[str] = None) -> int:
    return get_setting_with_fallback("max_planning_context_chars", 250000, int, mission_id)

def get_writing_previous_content_preview_chars(mission_id: Optional[str] = None) -> int:
    return get_setting_with_fallback("writing_previous_content_preview_chars", 30000, int, mission_id)

def get_research_note_content_limit(mission_id: Optional[str] = None) -> int:
    return get_setting_with_fallback("research_note_content_limit", 32000, int, mission_id)

def get_writing_agent_max_context_chars(mission_id: Optional[str] = None) -> int:
    """Maximum characters for the entire writing agent context (all notes + previous sections + outline)"""
    return get_setting_with_fallback("writing_agent_max_context_chars", 300000, int, mission_id)

# --- Search Provider Settings ---
def get_web_search_provider(mission_id: Optional[str] = None) -> str:
    """Get the web search provider from user settings or environment."""
    # Check user settings first
    user_settings = get_user_settings()
    if user_settings:
        search_settings = user_settings.get("search", {})
        if search_settings and search_settings.get("provider"):
            return search_settings["provider"].lower()
    
    # Fallback to environment variable
    env_value = os.getenv("WEB_SEARCH_PROVIDER", "tavily")
    return env_value.lower()

def get_tavily_api_key(mission_id: Optional[str] = None) -> Optional[str]:
    """Get the Tavily API key from user settings or environment."""
    # Check user settings first
    user_settings = get_user_settings()
    if user_settings:
        search_settings = user_settings.get("search", {})
        if search_settings and search_settings.get("tavily_api_key"):
            return search_settings["tavily_api_key"]
    
    # Fallback to environment variable
    return os.getenv("TAVILY_API_KEY")

def get_linkup_api_key(mission_id: Optional[str] = None) -> Optional[str]:
    """Get the LinkUp API key from user settings or environment."""
    # Check user settings first
    user_settings = get_user_settings()
    if user_settings:
        search_settings = user_settings.get("search", {})
        if search_settings and search_settings.get("linkup_api_key"):
            return search_settings["linkup_api_key"]
    
    # Fallback to environment variable
    return os.getenv("LINKUP_API_KEY")

def get_jina_api_key(mission_id: Optional[str] = None) -> Optional[str]:
    """Get the Jina API key from user settings or environment."""
    # Check user settings first
    user_settings = get_user_settings()
    if user_settings:
        search_settings = user_settings.get("search", {})
        if search_settings and search_settings.get("jina_api_key"):
            return search_settings["jina_api_key"]
    
    # Fallback to environment variable
    return os.getenv("JINA_API_KEY")

def get_searxng_base_url(mission_id: Optional[str] = None) -> Optional[str]:
    """Get the SearXNG base URL from user settings or environment."""
    # Check user settings first
    user_settings = get_user_settings()
    if user_settings:
        search_settings = user_settings.get("search", {})
        if search_settings and search_settings.get("searxng_base_url"):
            return search_settings["searxng_base_url"]
    
    # Fallback to environment variable
    return os.getenv("SEARXNG_BASE_URL")

def get_searxng_categories(mission_id: Optional[str] = None) -> str:
    """Get the SearXNG categories from user settings or environment."""
    # Check user settings first
    user_settings = get_user_settings()
    if user_settings:
        search_settings = user_settings.get("search", {})
        if search_settings and search_settings.get("searxng_categories"):
            return search_settings["searxng_categories"]
    
    # Fallback to environment variable
    return os.getenv("SEARXNG_CATEGORIES", "general")


def get_searxng_engines(mission_id: Optional[str] = None) -> str:
    """Get the comma-separated SearXNG engine list from user settings or environment."""
    user_settings = get_user_settings()
    if user_settings:
        search_settings = user_settings.get("search", {})
        if search_settings and search_settings.get("searxng_engines"):
            return search_settings["searxng_engines"]

    return os.getenv("SEARXNG_ENGINES", "google,bing,duckduckgo")


def get_search_depth(mission_id: Optional[str] = None) -> str:
    """Get the search depth (standard/advanced) from user settings or environment."""
    # Check user settings first
    user_settings = get_user_settings()
    if user_settings:
        search_settings = user_settings.get("search", {})
        if search_settings and search_settings.get("search_depth"):
            depth = search_settings["search_depth"]
            if depth in ["standard", "advanced", "basic", "deep"]:
                # Map to provider-specific values
                return depth
    
    # Fallback to environment variable then default
    return os.getenv("SEARCH_DEPTH", "standard")

def get_max_query_length(mission_id: Optional[str] = None) -> int:
    """Get the maximum query length for web search from user settings or environment."""
    # Check user settings first
    user_settings = get_user_settings()
    if user_settings:
        search_settings = user_settings.get("search", {})
        if search_settings and search_settings.get("max_query_length"):
            try:
                max_length = int(search_settings["max_query_length"])
                # Ensure it's within reasonable bounds (100-400 chars)
                return max(100, min(400, max_length))
            except (ValueError, TypeError):
                pass
    
    # Fallback to environment variable then default
    try:
        max_length = int(os.getenv("MAX_QUERY_LENGTH", "350"))
        return max(100, min(400, max_length))
    except (ValueError, TypeError):
        return 350  # Safe default that works with Tavily

# --- Web Fetch Provider Settings ---
def get_web_fetch_provider(mission_id: Optional[str] = None) -> str:
    """Get the web fetch provider from user settings or environment."""
    # Check user settings first
    user_settings = get_user_settings()
    if user_settings:
        web_fetch_settings = user_settings.get("web_fetch", {})
        if web_fetch_settings and web_fetch_settings.get("provider"):
            return web_fetch_settings["provider"].lower()
    
    # Fallback to environment variable
    env_value = os.getenv("WEB_FETCH_PROVIDER", "original")
    return env_value.lower()

def get_jina_browser_engine(mission_id: Optional[str] = None) -> str:
    """Get Jina browser engine setting."""
    user_settings = get_user_settings()
    if user_settings:
        web_fetch_settings = user_settings.get("web_fetch", {})
        if web_fetch_settings and web_fetch_settings.get("jina_browser_engine"):
            return web_fetch_settings["jina_browser_engine"]
    return os.getenv("JINA_BROWSER_ENGINE", "default")

def get_jina_content_format(mission_id: Optional[str] = None) -> str:
    """Get Jina content format setting."""
    user_settings = get_user_settings()
    if user_settings:
        web_fetch_settings = user_settings.get("web_fetch", {})
        if web_fetch_settings and web_fetch_settings.get("jina_content_format"):
            return web_fetch_settings["jina_content_format"]
    return os.getenv("JINA_CONTENT_FORMAT", "default")

# --- Jina Search Settings ---
def get_jina_read_full_content(mission_id: Optional[str] = None) -> bool:
    """Get Jina read full content setting for search."""
    user_settings = get_user_settings()
    if user_settings:
        search_settings = user_settings.get("search", {})
        if search_settings and "jina_read_full_content" in search_settings:
            return bool(search_settings["jina_read_full_content"])
    return False

def get_jina_remove_images(mission_id: Optional[str] = None) -> bool:
    """Get Jina remove images setting."""
    user_settings = get_user_settings()
    if user_settings:
        web_fetch_settings = user_settings.get("web_fetch", {})
        if web_fetch_settings and "jina_remove_images" in web_fetch_settings:
            return bool(web_fetch_settings["jina_remove_images"])
    return True  # Default to True (remove images)

def get_jina_fetch_favicons(mission_id: Optional[str] = None) -> bool:
    """Get Jina fetch favicons setting for search."""
    user_settings = get_user_settings()
    if user_settings:
        search_settings = user_settings.get("search", {})
        if search_settings and "jina_fetch_favicons" in search_settings:
            return bool(search_settings["jina_fetch_favicons"])
    return False

def get_jina_bypass_cache(mission_id: Optional[str] = None) -> bool:
    """Get Jina bypass cache setting for search."""
    user_settings = get_user_settings()
    if user_settings:
        search_settings = user_settings.get("search", {})
        if search_settings and "jina_bypass_cache" in search_settings:
            return bool(search_settings["jina_bypass_cache"])
    return False

# --- AI Provider Settings ---
def get_ai_provider_config(provider_name: str, mission_id: Optional[str] = None) -> Dict[str, Any]:
    """Get AI provider configuration from user settings or environment."""
    # Check user settings first
    user_settings = get_user_settings()
    if user_settings:
        ai_endpoints = user_settings.get("ai_endpoints", {})
        providers = ai_endpoints.get("providers", {})
        if provider_name in providers:
            provider_config = providers[provider_name]
            if provider_config.get("enabled", False):
                return {
                    "api_key": provider_config.get("api_key"),
                    "base_url": provider_config.get("base_url")
                }
    
    # Fallback to environment variables
    if provider_name == "openrouter":
        return {
            "api_key": os.getenv("OPENROUTER_API_KEY"),
            "base_url": os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1/")
        }
    elif provider_name == "local":
        return {
            "api_key": os.getenv("LOCAL_LLM_API_KEY", "none"),
            "base_url": os.getenv("LOCAL_LLM_BASE_URL", "http://127.0.0.1:5000/v1/")
        }
    elif provider_name == "custom":
        # Custom provider configuration comes from user settings
        # This will be handled by the user settings above
        return {"api_key": None, "base_url": None}
    else:
        return {"api_key": None, "base_url": None}

def get_fast_llm_provider(mission_id: Optional[str] = None) -> str:
    """Get the fast LLM provider from user settings or environment."""
    # Check user settings first
    user_settings = get_user_settings()
    if user_settings:
        ai_endpoints = user_settings.get("ai_endpoints", {})
        models = ai_endpoints.get("models", {})
        if "fast" in models:
            # Extract provider from model endpoint
            fast_model = models["fast"]
            if fast_model.startswith("openrouter/"):
                return "openrouter"
            elif fast_model.startswith("local/"):
                return "local"
    
    return get_setting_with_fallback("FAST_LLM_PROVIDER", "openrouter", str, mission_id)

def get_mid_llm_provider(mission_id: Optional[str] = None) -> str:
    """Get the mid LLM provider from user settings or environment."""
    # Check user settings first
    user_settings = get_user_settings()
    if user_settings:
        ai_endpoints = user_settings.get("ai_endpoints", {})
        models = ai_endpoints.get("models", {})
        if "mid" in models:
            # Extract provider from model endpoint
            mid_model = models["mid"]
            if mid_model.startswith("openrouter/"):
                return "openrouter"
            elif mid_model.startswith("local/"):
                return "local"
    
    return get_setting_with_fallback("MID_LLM_PROVIDER", "openrouter", str, mission_id)

def get_intelligent_llm_provider(mission_id: Optional[str] = None) -> str:
    """Get the intelligent LLM provider from user settings or environment."""
    # Check user settings first
    user_settings = get_user_settings()
    if user_settings:
        ai_endpoints = user_settings.get("ai_endpoints", {})
        models = ai_endpoints.get("models", {})
        if "intelligent" in models:
            # Extract provider from model endpoint
            intelligent_model = models["intelligent"]
            if intelligent_model.startswith("openrouter/"):
                return "openrouter"
            elif intelligent_model.startswith("local/"):
                return "local"
    
    return get_setting_with_fallback("INTELLIGENT_LLM_PROVIDER", "openrouter", str, mission_id)

def get_verifier_llm_provider(mission_id: Optional[str] = None) -> str:
    """Get the verifier LLM provider from user settings or environment."""
    # Check user settings first
    user_settings = get_user_settings()
    if user_settings:
        ai_endpoints = user_settings.get("ai_endpoints", {})
        models = ai_endpoints.get("models", {})
        if "verifier" in models:
            # Extract provider from model endpoint
            verifier_model = models["verifier"]
            if verifier_model.startswith("openrouter/"):
                return "openrouter"
            elif verifier_model.startswith("local/"):
                return "local"
    
    return get_setting_with_fallback("VERIFIER_LLM_PROVIDER", "openrouter", str, mission_id)

# --- Model Name Functions ---
def get_fast_model_name(mission_id: Optional[str] = None) -> str:
    """Get the fast model name from user settings or environment."""
    # Check user settings first
    user_settings = get_user_settings()
    if user_settings:
        ai_endpoints = user_settings.get("ai_endpoints", {})
        
        # NEW: Check advanced_models structure first
        advanced_models = ai_endpoints.get("advanced_models", {})
        if "fast" in advanced_models and advanced_models["fast"].get("model_name"):
            model_name = advanced_models["fast"]["model_name"]
            print(f"[DEBUG] Using fast model from user settings: {model_name}")
            return model_name
        
        # OLD: Fallback to old models structure for backward compatibility
        models = ai_endpoints.get("models", {})
        if "fast" in models and models["fast"]:
            model_name = models["fast"]
            print(f"[DEBUG] Using fast model from old settings: {model_name}")
            return model_name
    
    # Fallback to environment variables
    provider = get_fast_llm_provider(mission_id)
    if provider == "local":
        model_name = os.getenv("LOCAL_LLM_FAST_MODEL")
    else:
        model_name = os.getenv("OPENROUTER_FAST_MODEL")
    
    if model_name:
        print(f"[DEBUG] Using fast model from environment: {model_name}")
        return model_name
    
    # No fallback - require user configuration
    print(f"[DEBUG] No fast model found in user settings or environment")
    raise ValueError(f"No fast model configured for provider '{provider}'. Please configure your AI model settings in the user interface.")

def get_mid_model_name(mission_id: Optional[str] = None) -> str:
    """Get the mid model name from user settings or environment."""
    # Check user settings first
    user_settings = get_user_settings()
    print(f"[DEBUG] get_mid_model_name: user_settings available: {bool(user_settings)}")
    
    if user_settings:
        ai_endpoints = user_settings.get("ai_endpoints", {})
        print(f"[DEBUG] get_mid_model_name: ai_endpoints keys: {list(ai_endpoints.keys())}")
        
        # NEW: Check advanced_models structure first
        advanced_models = ai_endpoints.get("advanced_models", {})
        print(f"[DEBUG] get_mid_model_name: advanced_models keys: {list(advanced_models.keys())}")
        
        if "mid" in advanced_models:
            mid_config = advanced_models["mid"]
            print(f"[DEBUG] get_mid_model_name: mid config keys: {sorted(k for k in mid_config if 'key' not in k.lower())}")  # never print values: may hold an api_key
            model_name = mid_config.get("model_name")
            if model_name:
                print(f"[DEBUG] Using mid model from user settings: {model_name}")
                return model_name
            else:
                print(f"[DEBUG] get_mid_model_name: mid config exists but no model_name")
        else:
            print(f"[DEBUG] get_mid_model_name: 'mid' not found in advanced_models")
        
        # OLD: Fallback to old models structure for backward compatibility
        models = ai_endpoints.get("models", {})
        print(f"[DEBUG] get_mid_model_name: models keys: {list(models.keys())}")
        
        if "mid" in models and models["mid"]:
            model_name = models["mid"]
            print(f"[DEBUG] Using mid model from old settings: {model_name}")
            return model_name
        else:
            print(f"[DEBUG] get_mid_model_name: 'mid' not found in models or is empty")
    else:
        print(f"[DEBUG] get_mid_model_name: No user settings available")
    
    # Fallback to environment variables
    provider = get_mid_llm_provider(mission_id)
    print(f"[DEBUG] get_mid_model_name: provider: {provider}")
    
    if provider == "local":
        model_name = os.getenv("LOCAL_LLM_MID_MODEL")
    else:
        model_name = os.getenv("OPENROUTER_MID_MODEL")
    
    print(f"[DEBUG] get_mid_model_name: environment model_name: {model_name}")
    
    if model_name:
        print(f"[DEBUG] Using mid model from environment: {model_name}")
        return model_name
    
    # No fallback - require user configuration
    print(f"[DEBUG] No mid model found in user settings or environment")
    raise ValueError(f"No mid model configured for provider '{provider}'. Please configure your AI model settings in the user interface.")

def get_intelligent_model_name(mission_id: Optional[str] = None) -> str:
    """Get the intelligent model name from user settings or environment."""
    # Check user settings first
    user_settings = get_user_settings()
    if user_settings:
        ai_endpoints = user_settings.get("ai_endpoints", {})
        
        # NEW: Check advanced_models structure first
        advanced_models = ai_endpoints.get("advanced_models", {})
        if "intelligent" in advanced_models and advanced_models["intelligent"].get("model_name"):
            model_name = advanced_models["intelligent"]["model_name"]
            print(f"[DEBUG] Using intelligent model from user settings: {model_name}")
            return model_name
        
        # OLD: Fallback to old models structure for backward compatibility
        models = ai_endpoints.get("models", {})
        if "intelligent" in models and models["intelligent"]:
            model_name = models["intelligent"]
            print(f"[DEBUG] Using intelligent model from old settings: {model_name}")
            return model_name
    
    # Fallback to environment variables (no hardcoded defaults)
    provider = get_intelligent_llm_provider(mission_id)
    if provider == "local":
        model_name = os.getenv("LOCAL_LLM_INTELLIGENT_MODEL")
    else:
        model_name = os.getenv("OPENROUTER_INTELLIGENT_MODEL")
    
    if not model_name:
        raise ValueError(f"No intelligent model configured for provider '{provider}'. Please configure your AI model settings in the user interface.")
    
    print(f"[DEBUG] Using intelligent model from environment: {model_name}")
    return model_name

def get_verifier_model_name(mission_id: Optional[str] = None) -> str:
    """Get the verifier model name from user settings or environment."""
    # Check user settings first
    user_settings = get_user_settings()
    if user_settings:
        ai_endpoints = user_settings.get("ai_endpoints", {})
        
        # NEW: Check advanced_models structure first
        advanced_models = ai_endpoints.get("advanced_models", {})
        if "verifier" in advanced_models and advanced_models["verifier"].get("model_name"):
            model_name = advanced_models["verifier"]["model_name"]
            print(f"[DEBUG] Using verifier model from user settings: {model_name}")
            return model_name
        
        # OLD: Fallback to old models structure for backward compatibility
        models = ai_endpoints.get("models", {})
        if "verifier" in models and models["verifier"]:
            model_name = models["verifier"]
            print(f"[DEBUG] Using verifier model from old settings: {model_name}")
            return model_name
    
    # Fallback to environment variables (no hardcoded defaults)
    provider = get_verifier_llm_provider(mission_id)
    if provider == "local":
        model_name = os.getenv("LOCAL_LLM_VERIFIER_MODEL")
    else:
        model_name = os.getenv("OPENROUTER_VERIFIER_MODEL")
    
    if not model_name:
        raise ValueError(f"No verifier model configured for provider '{provider}'. Please configure your AI model settings in the user interface.")
    
    print(f"[DEBUG] Using verifier model from environment: {model_name}")
    return model_name

def get_model_name(model_type: str, mission_id: Optional[str] = None) -> str:
    """Gets the appropriate model name based on user settings and provider configuration."""
    if model_type == "fast" or model_type == "light":  # Support both new and old names
        return get_fast_model_name(mission_id)
    elif model_type == "mid" or model_type == "heavy":  # Support both new and old names
        return get_mid_model_name(mission_id)
    elif model_type == "intelligent" or model_type == "beast":  # Support both new and old names
        return get_intelligent_model_name(mission_id)
    elif model_type == "verifier":
        return get_verifier_model_name(mission_id)
    else:
        # Fallback to mid model
        print(f"Warning: Unknown model type '{model_type}' requested. Falling back to mid model.")
        return get_mid_model_name(mission_id)
