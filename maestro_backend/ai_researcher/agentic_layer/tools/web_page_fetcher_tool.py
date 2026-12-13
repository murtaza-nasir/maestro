import logging
import requests
import asyncio
import threading
import fitz # PyMuPDF
import io
from newspaper import Article, ArticleException
from pydantic import BaseModel, Field
from typing import Dict, Any, Optional, Callable
import queue
import os
import hashlib
import datetime
import pathlib
import json
import re
from ai_researcher import config # Import config to access cache settings
from ai_researcher.core_rag.metadata_extractor import MetadataExtractor # Import the extractor
from ai_researcher.dynamic_config import get_web_fetch_provider
from ai_researcher.global_semaphore import ProcessWideSemaphore
from utils.url_guard import safe_requests_get, UnsafeURLError, POLICY_PUBLIC

logger = logging.getLogger(__name__)

# Process-wide limit on concurrent web fetches. Missions run in separate threads/event loops,
# so this must be a cross-loop semaphore for the limit to actually bind.
_WEB_FETCH_SEMAPHORE = None
_SEMAPHORE_LOCK = threading.Lock()

def get_web_fetch_semaphore():
    """Get the process-wide web fetch semaphore (max WEB_FETCH_MAX_CONCURRENT, default 3)."""
    global _WEB_FETCH_SEMAPHORE
    with _SEMAPHORE_LOCK:
        if _WEB_FETCH_SEMAPHORE is None:
            _WEB_FETCH_SEMAPHORE = ProcessWideSemaphore(int(os.getenv("WEB_FETCH_MAX_CONCURRENT", "3")))
        return _WEB_FETCH_SEMAPHORE

# Download limits (override with environment variables)
MAX_DOWNLOAD_BYTES = int(os.getenv("WEB_FETCH_MAX_BYTES", str(10 * 1024 * 1024)))  # 10 MB
MAX_PDF_PAGES = int(os.getenv("WEB_FETCH_MAX_PDF_PAGES", "300"))

_CHARSET_HEADER_RE = re.compile(r"charset\s*=\s*[\"']?([\w.:-]+)", re.IGNORECASE)
_CHARSET_META_RE = re.compile(rb"<meta[^>]+charset\s*=\s*[\"']?\s*([\w.:-]+)", re.IGNORECASE)


class ContentTooLargeError(Exception):
    """The response body exceeded WEB_FETCH_MAX_BYTES."""


def decode_html_bytes(data: bytes, content_type: str = "") -> str:
    """
    Decodes a page the same way for live fetches and cache reads. requests guesses
    ISO-8859-1 for text/* without a charset, which garbles UTF-8 pages, so: declared charset
    (header, then <meta>), then UTF-8, then statistical detection, then latin-1.
    """
    candidates = []
    m = _CHARSET_HEADER_RE.search(content_type or "")
    if m:
        candidates.append(m.group(1))
    m = _CHARSET_META_RE.search(data[:4096])
    if m:
        candidates.append(m.group(1).decode("ascii", errors="ignore"))
    candidates.append("utf-8")
    for enc in candidates:
        try:
            return data.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    try:
        from charset_normalizer import from_bytes
        best = from_bytes(data).best()
        if best is not None:
            return str(best)
    except Exception:
        pass
    return data.decode("latin-1", errors="replace")


def extract_pdf_text(data: bytes, max_pages: int = MAX_PDF_PAGES) -> str:
    """Extracts text from the first max_pages pages of a PDF (blocking; run in a thread)."""
    doc = fitz.open(stream=data, filetype="pdf")
    try:
        total_pages = len(doc)
        if total_pages > max_pages:
            logger.warning(f"PDF has {total_pages} pages; extracting only the first {max_pages}")
        parts = []
        for page_num in range(min(total_pages, max_pages)):
            parts.append(doc.load_page(page_num).get_text("text"))
        return "\n".join(parts).strip()
    finally:
        doc.close()


def parse_html_article(url: str, html: str):
    """Parses HTML with newspaper3k (blocking; run in a thread). Returns (text, title)."""
    article = Article(url)
    article.set_html(html)
    article.parse()
    return article.text, article.title


def download_limited(session, url: str, max_bytes: int = MAX_DOWNLOAD_BYTES, timeout: int = 30):
    """
    Blocking download that refuses unsafe URLs/redirects (SSRF) and stops at max_bytes.
    Returns (body_bytes, content_type). Raises UnsafeURLError, ContentTooLargeError,
    or requests exceptions (HTTPError for 4xx/5xx).
    """
    response = safe_requests_get(session, url, POLICY_PUBLIC, timeout=timeout, stream=True)
    try:
        response.raise_for_status()
        declared = response.headers.get("Content-Length", "")
        if declared.isdigit() and int(declared) > max_bytes:
            raise ContentTooLargeError(f"Content-Length {declared} exceeds limit of {max_bytes} bytes")
        chunks = []
        total = 0
        for chunk in response.iter_content(chunk_size=65536):
            total += len(chunk)
            if total > max_bytes:
                raise ContentTooLargeError(f"Response exceeded limit of {max_bytes} bytes")
            chunks.append(chunk)
        return b"".join(chunks), response.headers.get("Content-Type", "").lower()
    finally:
        response.close()


# Define cache directory relative to this file or project root
# Assuming the script runs from the project root where ai_researcher dir exists
CACHE_DIR = pathlib.Path("ai_researcher/data/web_cache/")

# Define the input schema
class WebPageFetcherInput(BaseModel):
    url: str = Field(..., description="The URL of the web page to fetch and extract content from.")
    # Optional: Add timeout? User-agent?

class WebPageFetcherTool:
    """
    Tool for fetching the main content of a web page given its URL.
    Uses 'requests' for download, 'newspaper3k'/'PyMuPDF' for text extraction,
    and 'MetadataExtractor' for structured metadata. Caches results.
    """
    def __init__(self):
        self.name = "fetch_web_page_content"
        self.description = "Fetches web page content (HTML/PDF), extracts text, and attempts to extract structured metadata (title, authors, etc.). Uses a local cache."
        self.parameters_schema = WebPageFetcherInput
        # Instantiate the metadata extractor
        # Consider making API key/model configurable if needed outside default .env/config
        self.metadata_extractor = MetadataExtractor()
        logger.info("WebPageFetcherTool initialized with MetadataExtractor.")
        # Cache the Jina fetcher instance to avoid re-initialization
        self._jina_fetcher = None
        # Ensure cache directory exists
        try:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            logger.info(f"Cache directory ensured at: {CACHE_DIR.resolve()}")
        except Exception as e:
            logger.error(f"Failed to create cache directory {CACHE_DIR}: {e}", exc_info=True)


    async def execute(
        self,
         url: str,
         update_callback: Optional[Callable] = None, # Added callback
         log_queue: Optional[queue.Queue] = None,     # Added queue
         mission_id: Optional[str] = None      # <-- Add mission_id
    ) -> Dict[str, Any]:
        """
        Executes the web page fetching and content extraction.

         Args:
             url: The URL of the web page.
             update_callback: Optional callback function for sending updates.
             log_queue: Optional queue for logging updates.
            mission_id: Optional ID of the current mission for context in callbacks.


        Returns:
            A dictionary containing the extracted text under the key 'text', 'title', and 'metadata' on success,
            or a dictionary with an 'error' key on failure.
        """
        # FIRST: Check if this is an arXiv URL - this takes priority over fetch provider
        # ArXiv papers should always use the specialized fetcher regardless of provider setting
        from ai_researcher.agentic_layer.tools.arxiv_fetcher_tool import ArXivFetcherTool
        is_arxiv, arxiv_id = ArXivFetcherTool.is_arxiv_url(url)
        
        if is_arxiv:
            logger.info(f"Detected arXiv URL, using specialized ArXiv fetcher for paper ID: {arxiv_id}")
            try:
                if not hasattr(self, '_arxiv_fetcher'):
                    self._arxiv_fetcher = ArXivFetcherTool()
                return await self._arxiv_fetcher.execute(url, update_callback, log_queue, mission_id)
            except Exception as e:
                logger.error(f"ArXiv fetcher failed, falling back to regular fetching: {e}")
                # Continue with regular fetching if ArXiv fetcher fails
        
        # SECOND: Check which web fetch provider to use for non-arXiv URLs
        fetch_provider = get_web_fetch_provider(mission_id)
        
        # If Jina is explicitly requested, use it directly
        if fetch_provider == "jina":
            try:
                # Use cached Jina fetcher instance or create new one
                if not self._jina_fetcher:
                    from ai_researcher.agentic_layer.tools.jina_web_fetcher_tool import JinaWebFetcherTool
                    self._jina_fetcher = JinaWebFetcherTool()
                    logger.debug("Created new JinaWebFetcherTool instance (cached for reuse)")
                return await self._jina_fetcher.execute(url, update_callback, log_queue, mission_id)
            except ImportError:
                logger.warning("Jina fetcher requested but not available, falling back to original fetcher")
            except Exception as e:
                logger.error(f"Error using Jina fetcher, falling back to original: {e}")
        
        # For fallback mode, we'll try original first, then Jina if it fails
        use_jina_fallback = fetch_provider == "original_with_jina_fallback"
        
        logger.info(f"Executing WebPageFetcherTool for URL: {url}")

        # --- Cache Check ---
        cache_key = hashlib.sha256(url.encode()).hexdigest()
        cache_content_path = CACHE_DIR / f"{cache_key}.cache"
        cache_meta_path = CACHE_DIR / f"{cache_key}.meta.json"
        cache_hit = False
        extracted_text = None
        extracted_title = None
        extracted_metadata = None # Initialize metadata variable

        if cache_content_path.exists() and cache_meta_path.exists():
            try:
                mod_time_timestamp = os.path.getmtime(cache_content_path)
                mod_time = datetime.datetime.fromtimestamp(mod_time_timestamp, tz=datetime.timezone.utc) # Use timezone-aware datetime
                expiration_delta = datetime.timedelta(days=config.WEB_CACHE_EXPIRATION_DAYS)
                now = datetime.datetime.now(datetime.timezone.utc) # Use timezone-aware datetime

                if (now - mod_time) < expiration_delta:
                    logger.info(f"Cache hit for URL: {url} (Key: {cache_key})")
                    # Read metadata first
                    with open(cache_meta_path, 'r', encoding='utf-8') as f_meta:
                        metadata_cache = json.load(f_meta) # Rename to avoid conflict
                    content_type = metadata_cache.get('content_type', '').lower()
                    extracted_title = metadata_cache.get('title', url) # Use URL as fallback title from cache
                    extracted_metadata = metadata_cache.get('extracted_metadata') # Load cached metadata

                    # Read cached content
                    with open(cache_content_path, 'rb') as f_content:
                        cached_content_bytes = f_content.read()

                    # Process cached content based on stored content type
                    is_pdf = 'application/pdf' in content_type

                    if is_pdf:
                        logger.info(f"Processing cached PDF content for URL: {url}")
                        try:
                            extracted_text = await asyncio.to_thread(extract_pdf_text, cached_content_bytes)
                            if not extracted_text:
                                logger.warning(f"PyMuPDF extracted no text from cached PDF: {url}")
                                # Fall through to re-fetch if cached extraction failed
                            else:
                                cache_hit = True
                                logger.info(f"Successfully extracted ~{len(extracted_text)} characters from cached PDF: {url}")
                        except Exception as pdf_err:
                            logger.error(f"Error processing cached PDF content from {url}: {pdf_err}. Will re-fetch.", exc_info=True)
                            # Invalidate cache by removing files if processing fails
                            cache_content_path.unlink(missing_ok=True)
                            cache_meta_path.unlink(missing_ok=True)

                    else: # Process as HTML
                        logger.info(f"Processing cached HTML content for URL: {url}")
                        try:
                            # Same decoding as the live fetch (charset header/meta/UTF-8/detection)
                            cached_html = decode_html_bytes(cached_content_bytes, content_type)
                            extracted_text, article_title = await asyncio.to_thread(parse_html_article, url, cached_html)
                            # Use title from metadata, but newspaper might find a better one if metadata was just URL
                            if not extracted_title or extracted_title == url:
                                extracted_title = article_title if article_title else url

                            if not extracted_text:
                                logger.warning(f"Newspaper3k could not extract main text from cached HTML: {url}. Title: '{extracted_title}'")
                                # Fall through to re-fetch
                            else:
                                cache_hit = True
                                logger.info(f"Successfully extracted ~{len(extracted_text)} characters from cached HTML: {url}. Title: '{extracted_title}'")
                        except Exception as html_err: # Catch broader errors during cached processing
                            logger.error(f"Error processing cached HTML content from {url}: {html_err}. Will re-fetch.", exc_info=True)
                            # Invalidate cache
                            cache_content_path.unlink(missing_ok=True)
                            cache_meta_path.unlink(missing_ok=True)

                else:
                    logger.info(f"Cache expired for URL: {url} (Key: {cache_key}). Will re-fetch.")
                    # Optionally remove expired files here or let them be overwritten
                    cache_content_path.unlink(missing_ok=True)
                    cache_meta_path.unlink(missing_ok=True)

            except Exception as cache_err:
                logger.error(f"Error reading cache for URL {url} (Key: {cache_key}): {cache_err}. Will re-fetch.", exc_info=True)
                # Attempt to remove potentially corrupted cache files
                cache_content_path.unlink(missing_ok=True)
                cache_meta_path.unlink(missing_ok=True)
        else:
             logger.info(f"Cache miss for URL: {url} (Key: {cache_key}). Will fetch.")


        # --- If Cache Hit and Processed Successfully, Return ---
        if cache_hit and extracted_text is not None:
            logger.info(f"Returning cached content and metadata for {url}")
            # Return cached text, title, and metadata
            return {"text": extracted_text, "title": extracted_title, "metadata": extracted_metadata}


        # --- Cache Miss or Failure: Proceed with Live Fetch ---
        logger.info(f"Proceeding with live fetch for URL: {url}")
        # --- Send Feedback: Starting Fetch ---
        if update_callback and log_queue:
            feedback_payload = {"type": "web_fetch_start", "url": url}
            try:
                # Pass only the queue and the payload, matching the 2-arg wrapper
                update_callback(log_queue, feedback_payload)
                logger.debug(f"Sent web_fetch_start feedback payload for URL '{url}'")
            except Exception as cb_e:
                logger.error(f"Failed to send web_fetch_start feedback payload via callback: {cb_e}", exc_info=False)
        # --- End Feedback ---

        try:
            # Configure requests session with more browser-like headers
            session = requests.Session()
            headers = {
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/118.0.0.0 Safari/537.36', # Updated Chrome version
                'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7',
                'Accept-Language': 'en-US,en;q=0.9',
                'Accept-Encoding': 'gzip, deflate, br', # Allow compressed responses
                'DNT': '1', # Do Not Track
                'Upgrade-Insecure-Requests': '1'
            }
            session.headers.update(headers)

            # Download with the semaphore held; blocking I/O runs in a worker thread.
            # safe_requests_get refuses private/internal targets (including via redirects).
            async with get_web_fetch_semaphore():
                logger.debug(f"Acquired semaphore for native fetch of {url}")
                try:
                    downloaded_content_bytes, content_type = await asyncio.to_thread(download_limited, session, url)
                except UnsafeURLError as blocked:
                    logger.warning(f"Blocked fetch of {url}: {blocked}")
                    return {"error": f"URL blocked by outbound safety policy: {blocked}", "error_type": "blocked_url", "url": url}
                except ContentTooLargeError as too_large:
                    logger.warning(f"Skipping {url}: {too_large}")
                    return {"error": f"Content too large to fetch: {too_large}", "error_type": "too_large", "url": url}
                logger.debug(f"Released semaphore for native fetch of {url}")

            is_pdf = 'application/pdf' in content_type or url.lower().endswith('.pdf')
            preliminary_title = url

            # --- Extract text first; only cache content that actually yielded text ---
            if is_pdf:
                logger.info(f"Processing downloaded PDF content for URL: {url}.")
                try:
                    extracted_text = await asyncio.to_thread(extract_pdf_text, downloaded_content_bytes)
                except Exception as pdf_err:
                    error_msg = f"Error processing PDF content from {url}: {pdf_err}"
                    logger.error(error_msg, exc_info=True)
                    return {"error": error_msg}

                if not extracted_text:
                    logger.warning(f"PyMuPDF extracted no text from PDF: {url}")
                    return {"error": f"Successfully downloaded PDF, but no text could be extracted: {url}"}

                extracted_title = preliminary_title
                logger.info(f"Successfully extracted ~{len(extracted_text)} characters of text from PDF: {url}")
            else:
                # --- Process as HTML using newspaper3k ---
                logger.info(f"Processing downloaded non-PDF content for URL: {url} with newspaper3k.")
                try:
                    html_text = decode_html_bytes(downloaded_content_bytes, content_type)
                    extracted_text, article_title = await asyncio.to_thread(parse_html_article, url, html_text)
                    preliminary_title = article_title if article_title else url
                    extracted_title = preliminary_title

                    if not extracted_text:
                        logger.warning(f"Newspaper3k could not extract main text from HTML: {url}. Title found: '{extracted_title}'")
                        return {"error": f"Could not extract main text content from HTML page, although title '{extracted_title}' was found."}

                    logger.info(f"Successfully extracted ~{len(extracted_text)} characters of text from HTML: {url}. Title: '{extracted_title}'")

                except ArticleException as article_err:
                    error_msg = f"Newspaper3k failed to process HTML URL {url}: {article_err}"
                    logger.error(error_msg, exc_info=True)
                    return {"error": error_msg}
                # --- End HTML processing ---

            # --- Metadata Extraction (needs the extracted text) ---
            extracted_metadata = None
            if extracted_text and self.metadata_extractor:
                logger.info(f"Attempting metadata extraction for URL: {url}")
                try:
                    # Use the first part of the text for extraction (blocking LLM call -> thread)
                    text_sample = extracted_text[:self.metadata_extractor.max_text_sample]
                    extracted_metadata = await asyncio.to_thread(self.metadata_extractor.extract, text_sample)
                    if extracted_metadata:
                        logger.info(f"Successfully extracted metadata for URL: {url}")
                        # Ensure the original URL is part of the metadata for linking
                        extracted_metadata['url'] = url
                        # Update title if metadata extractor found a better one
                        if extracted_metadata.get('title'):
                            extracted_title = extracted_metadata['title']
                    else:
                        logger.warning(f"Metadata extraction returned None for URL: {url}")
                except Exception as meta_err:
                    logger.error(f"Error during metadata extraction for {url}: {meta_err}", exc_info=True)
            else:
                logger.warning(f"Skipping metadata extraction for {url} (no text or extractor unavailable).")

            # --- Write cache only now that the content is validated and metadata is known ---
            try:
                with open(cache_content_path, 'wb') as f_content:
                    f_content.write(downloaded_content_bytes)
                metadata = {
                    'url': url,
                    'content_type': content_type,
                    'title': extracted_title,
                    'fetch_time_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    'extracted_metadata': extracted_metadata,
                }
                with open(cache_meta_path, 'w', encoding='utf-8') as f_meta:
                    json.dump(metadata, f_meta, indent=4)
                logger.info(f"Saved content and metadata (including extracted) to cache for URL: {url} (Key: {cache_key})")
            except Exception as cache_write_err:
                logger.error(f"Failed to write to cache for URL {url} (Key: {cache_key}): {cache_write_err}", exc_info=True)
                # If caching fails, proceed without it, but log the error.

            # --- Send Feedback: Fetch Complete (Common for both PDF and HTML) ---
            if extracted_text is None: extracted_text = ""
            if extracted_title is None: extracted_title = url

            if update_callback and log_queue:
                feedback_payload = {
                    "type": "web_fetch_complete",
                    "url": url,
                    "title": extracted_title, # Use potentially updated title
                    "content_length": len(extracted_text),
                    "metadata_extracted": extracted_metadata is not None # Indicate if metadata was found
                }
                try:
                    # Pass only the queue and the payload, matching the 2-arg wrapper
                    update_callback(log_queue, feedback_payload)
                    logger.debug(f"Sent web_fetch_complete feedback payload for URL '{url}'")
                except Exception as cb_e:
                    logger.error(f"Failed to send web_fetch_complete feedback payload via callback: {cb_e}", exc_info=False)
            # --- End Feedback ---

            # Return text, title, and the extracted metadata
            return {"text": extracted_text, "title": extracted_title, "metadata": extracted_metadata}

        except requests.exceptions.Timeout:
            error_msg = f"Timeout occurred while trying to fetch URL: {url}"
            logger.error(error_msg)
            original_error = {"error": error_msg, "error_type": "timeout", "url": url}
            
            # Try Jina fallback if configured
            if use_jina_fallback:
                logger.info(f"Original fetcher timed out, attempting Jina fallback for {url}")
                return await self._try_jina_fallback(url, update_callback, log_queue, mission_id, original_error)
            
            return original_error
        except requests.exceptions.HTTPError as e:
            if e.response.status_code == 403:
                error_msg = f"Access denied (403 Forbidden) for URL: {url}. This website blocks automated access."
                logger.warning(error_msg)
                original_error = {
                    "error": error_msg, 
                    "error_type": "access_denied", 
                    "status_code": 403,
                    "url": url,
                    "suggestion": "This website restricts automated access. Consider using alternative sources or manual research for this content."
                }
                
                # Try Jina fallback if configured
                if use_jina_fallback:
                    logger.info(f"Original fetcher got 403, attempting Jina fallback for {url}")
                    return await self._try_jina_fallback(url, update_callback, log_queue, mission_id, original_error)
                
                return original_error
            elif e.response.status_code == 404:
                error_msg = f"Page not found (404) for URL: {url}"
                logger.warning(error_msg)
                return {"error": error_msg, "error_type": "not_found", "status_code": 404, "url": url}
            else:
                error_msg = f"HTTP error {e.response.status_code} occurred while fetching URL {url}: {e}"
                logger.error(error_msg)
                original_error = {"error": error_msg, "error_type": "http_error", "status_code": e.response.status_code, "url": url}
                
                # Try Jina fallback if configured
                if use_jina_fallback:
                    logger.info(f"Original fetcher got HTTP error {e.response.status_code}, attempting Jina fallback for {url}")
                    return await self._try_jina_fallback(url, update_callback, log_queue, mission_id, original_error)
                
                return original_error
        except requests.exceptions.RequestException as e:
            error_msg = f"Network error occurred while fetching URL {url}: {e}"
            logger.error(error_msg, exc_info=True)
            original_error = {"error": error_msg, "error_type": "network_error", "url": url}
            
            # Try Jina fallback if configured
            if use_jina_fallback:
                logger.info(f"Original fetcher got network error, attempting Jina fallback for {url}")
                return await self._try_jina_fallback(url, update_callback, log_queue, mission_id, original_error)
            
            return original_error
        except ArticleException as e:
            error_msg = f"Newspaper3k failed to process URL {url}: {e}"
            logger.error(error_msg, exc_info=True)
            original_error = {"error": error_msg}
            
            # Try Jina fallback if configured
            if use_jina_fallback:
                logger.info(f"Newspaper3k failed, attempting Jina fallback for {url}")
                return await self._try_jina_fallback(url, update_callback, log_queue, mission_id, original_error)
            
            return original_error
        except Exception as e:
            error_msg = f"An unexpected error occurred while processing URL {url}: {e}"
            logger.error(error_msg, exc_info=True)
            original_error = {"error": error_msg}
            
            # Try Jina fallback if configured
            if use_jina_fallback:
                logger.info(f"Original fetcher got unexpected error, attempting Jina fallback for {url}")
                return await self._try_jina_fallback(url, update_callback, log_queue, mission_id, original_error)
            
            return original_error
    
    async def _try_jina_fallback(self, url: str, update_callback, log_queue, mission_id, original_error: dict) -> dict:
        """Try Jina as a fallback when original fetcher fails."""
        try:
            # Use cached Jina fetcher instance or create new one
            if not self._jina_fetcher:
                from ai_researcher.agentic_layer.tools.jina_web_fetcher_tool import JinaWebFetcherTool
                self._jina_fetcher = JinaWebFetcherTool()
                logger.debug("Created new JinaWebFetcherTool instance for fallback")
            
            logger.info(f"Attempting Jina fallback fetch for {url}")
            result = await self._jina_fetcher.execute(url, update_callback, log_queue, mission_id)
            
            # If Jina succeeds, add a note that it was a fallback
            if "error" not in result:
                result["fetched_via"] = "jina_fallback"
                result["original_error"] = original_error.get("error_type", "unknown")
                logger.info(f"Jina fallback succeeded for {url}")
            
            return result
        except Exception as e:
            logger.error(f"Jina fallback also failed for {url}: {e}")
            # Return the original error if Jina also fails
            original_error["jina_fallback_error"] = str(e)
            return original_error
