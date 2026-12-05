"""Avatar service for external URL validation and fallback generation."""
import hashlib
import ipaddress
import re
from urllib.parse import urlparse


def validate_avatar_url(url: str | None) -> str | None:
    """Validate and normalize an avatar URL. Returns normalized URL or None if invalid."""
    if not url or not url.strip():
        return None
    url = url.strip()
    if len(url) > 2048:
        return None
    try:
        parsed = urlparse(url)
    except Exception:
        return None
    # Only HTTPS
    if parsed.scheme != "https":
        return None
    # No credentials in URL
    if parsed.username or parsed.password:
        return None
    # No localhost, private IPs, or reserved ranges
    if parsed.hostname:
        try:
            ip = ipaddress.ip_address(parsed.hostname)
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved:
                return None
        except ValueError:
            # Hostname is a domain, check for localhost
            if parsed.hostname.lower() in ("localhost", "127.0.0.1", "::1"):
                return None
    # Reject javascript:, data:, file:, etc.
    dangerous = ["javascript:", "data:", "file:", "ftp:", "about:", "blob:"]
    if any(url.lower().startswith(d) for d in dangerous):
        return None
    return url


def get_gravatar_url(email: str, size: int = 200) -> str:
    """Generate Gravatar URL from email using SHA-256 hash."""
    email_hash = hashlib.sha256(email.lower().strip().encode()).hexdigest()
    return f"https://www.gravatar.com/avatar/{email_hash}?s={size}&d=mp"


def get_dicebear_url(seed: str, style: str = "lorelei") -> str:
    """Generate DiceBear avatar URL with given seed and style."""
    # Sanitize seed to prevent URL injection
    seed = re.sub(r'[^a-zA-Z0-9_-]', '', seed)
    return f"https://api.dicebear.com/10.x/{style}/svg?seed={seed}"


def get_default_avatar(user) -> str:
    """Get the fallback avatar URL for a user (DiceBear generated from user ID)."""
    return get_dicebear_url(str(user.id)) if user else get_dicebear_url("default")
