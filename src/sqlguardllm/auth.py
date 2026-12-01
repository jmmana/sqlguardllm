"""Per-user identity for the remote MCP server: verify an OAuth access token, build the context.

Experimental: not covered by the 1.x stability guarantee (see docs/STABILITY.md); it may change
in a minor release.

    verifier = OIDCVerifier(issuer="https://auth.example.com/realms/acme", audience="sqlguardllm")
    identity = verifier.verify(token)          # raises AuthError, never returns a bad identity
    context, role = claims_to_context(policy.context_from_claims, identity.claims)

The token is verified with the issuer's public keys (JWKS) and nothing else: the signature, the
algorithm (only asymmetric ones, never ``none`` or ``HS*``), ``iss``, ``aud``, ``exp``, ``nbf``
and ``iat`` with a small clock skew. The context handed to the guard comes only from the claims
of a token that passed. Tokens are never logged and never put in an error message.

Needs ``pip install "sqlguardllm[oidc]"`` (PyJWT with cryptography). The core package keeps its
single dependency.
"""

from __future__ import annotations

import ipaddress
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlguardllm.result import PolicyError

__all__ = [
    "ALLOWED_ALGORITHMS",
    "AuthError",
    "Identity",
    "OIDCVerifier",
    "claims_to_context",
    "validate_context_from_claims",
]

# Asymmetric algorithms only. HS* would let anyone holding the public key forge tokens
# (algorithm confusion) and "none" is no signature at all: neither is ever accepted.
ALLOWED_ALGORITHMS: tuple[str, ...] = (
    "RS256",
    "RS384",
    "RS512",
    "PS256",
    "PS384",
    "PS512",
    "ES256",
    "ES384",
    "ES512",
    "EdDSA",
)
_KEY_TYPE = {"RS": "RSA", "PS": "RSA", "ES": "EC", "Ed": "OKP"}
MAX_LEEWAY = 300
MAX_TOKEN_BYTES = 16 * 1024
MAX_JWKS_BYTES = 1024 * 1024
MIN_RSA_BITS = 2048
_SEGMENT = r"[A-Za-z_][A-Za-z0-9_]*"
_TARGET = re.compile(rf"^{_SEGMENT}(\.{_SEGMENT})*$")


class AuthError(Exception):
    """The token or the issuer's keys can't be trusted. The message never holds the token."""


@dataclass(frozen=True)
class Identity:
    """A verified caller: who issued the token, who it is about and the claims that passed."""

    issuer: str
    subject: str
    claims: Mapping[str, Any]
    expires_at: int

    @property
    def key(self) -> str:
        """Stable id of the caller across sessions (issuer and subject), for taint and audit."""
        return f"{self.issuer}|{self.subject}"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def _default_get(url: str, timeout: float) -> bytes:
    """GET ``url`` without following redirects, at most ``MAX_JWKS_BYTES`` of body."""
    opener = urllib.request.build_opener(_NoRedirect)
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with opener.open(request, timeout=timeout) as response:
            body: bytes = response.read(MAX_JWKS_BYTES + 1)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise AuthError(f"cannot fetch {url}: {type(exc).__name__}") from None
    if len(body) > MAX_JWKS_BYTES:
        raise AuthError(f"{url} is too large")
    return body


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _check_url(url: str, label: str) -> None:
    parsed = urllib.parse.urlsplit(url)
    host = parsed.hostname or ""
    if parsed.scheme == "https" and host:
        return
    if parsed.scheme == "http" and _is_loopback(host):
        return  # local development only
    raise ValueError(f"{label} must be an https URL (http is accepted only for localhost)")


class OIDCVerifier:
    """Verify OAuth 2.1 / OIDC access tokens that are JWTs signed by one issuer.

    Args:
        issuer: The issuer URL exactly as it appears in the ``iss`` claim.
        audience: The value the ``aud`` claim must contain: the identifier of this server (the
            MCP server's canonical URI, or the API identifier your issuer uses).
        jwks_uri: Where the issuer publishes its keys. By default it is read once from
            ``{issuer}/.well-known/openid-configuration``, and that document's ``issuer`` must
            equal ``issuer``.
        algorithms: Subset of :data:`ALLOWED_ALGORITHMS` to accept. ``none`` and ``HS*`` are
            never accepted.
        leeway: Clock skew in seconds tolerated on ``exp``, ``nbf`` and ``iat`` (0 to 300).
        jwks_ttl: Seconds the key set is cached before it is fetched again.
        min_refetch_interval: Fewest seconds between two fetches of the key set. A token with a
            ``kid`` that isn't cached triggers a refetch (a key rotation), but never more often
            than this, so a flood of forged ``kid`` values can't hammer the issuer.
        timeout: Seconds for each HTTP request to the issuer.
        http_get: ``(url, timeout) -> bytes``; replaces the HTTP client (for tests).
        clock: Seconds since the epoch; replaces ``time.time`` (for tests).

    Raises:
        ValueError: On an invalid setting.
        ImportError: If ``PyJWT`` isn't installed (``pip install "sqlguardllm[oidc]"``).
    """

    def __init__(
        self,
        issuer: str,
        audience: str,
        *,
        jwks_uri: str | None = None,
        algorithms: Sequence[str] = ("RS256", "ES256"),
        leeway: float = 30,
        jwks_ttl: float = 3600,
        min_refetch_interval: float = 30,
        timeout: float = 5,
        http_get: Callable[[str, float], bytes] | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        try:
            import jwt  # noqa: PLC0415 - optional extra
        except ImportError as exc:  # pragma: no cover - depends on the environment
            raise ImportError(
                'OIDC needs the optional extra: pip install "sqlguardllm[oidc]"'
            ) from exc
        self._jwt = jwt
        if not isinstance(issuer, str) or not issuer.strip():
            raise ValueError("issuer must be a non-empty URL")
        if not isinstance(audience, str) or not audience.strip():
            raise ValueError("audience must be a non-empty string")
        _check_url(issuer, "issuer")
        if jwks_uri is not None:
            _check_url(jwks_uri, "jwks_uri")
        algs = tuple(algorithms)
        if not algs or any(a not in ALLOWED_ALGORITHMS for a in algs):
            raise ValueError(
                f"algorithms must be a non-empty subset of {', '.join(ALLOWED_ALGORITHMS)}"
            )
        for label, value in (("leeway", leeway), ("jwks_ttl", jwks_ttl)):
            if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
                raise ValueError(f"{label} must be a non-negative number")
        if not 0 <= leeway <= MAX_LEEWAY:
            raise ValueError(f"leeway must be between 0 and {MAX_LEEWAY} seconds")
        if min_refetch_interval < 0 or timeout <= 0:
            raise ValueError("min_refetch_interval and timeout must be positive")
        self.issuer = issuer
        self.audience = audience
        self.algorithms = algs
        self.leeway = leeway
        self._jwks_uri = jwks_uri
        self._ttl = jwks_ttl
        self._min_interval = min_refetch_interval
        self._timeout = timeout
        self._get = http_get or _default_get
        self._clock = clock
        self._lock = threading.Lock()
        self._keys: dict[str, dict[str, Any]] = {}
        self._fetched_at: float | None = None
        self._last_attempt: float | None = None

    # Keys ------------------------------------------------------------------------------------

    def _discover(self) -> str:
        url = f"{self.issuer.rstrip('/')}/.well-known/openid-configuration"
        try:
            document = json.loads(self._get(url, self._timeout))
        except ValueError:
            raise AuthError("the issuer's discovery document is not valid JSON") from None
        if not isinstance(document, dict) or document.get("issuer") != self.issuer:
            raise AuthError("the discovery document's issuer does not match the configured issuer")
        uri = document.get("jwks_uri")
        if not isinstance(uri, str):
            raise AuthError("the discovery document has no jwks_uri")
        try:
            _check_url(uri, "jwks_uri")
        except ValueError as exc:
            raise AuthError(str(exc)) from None
        return uri

    def _refresh(self) -> None:
        """Fetch the key set. The caller holds the lock and has checked the rate limit."""
        self._last_attempt = self._clock()
        if self._jwks_uri is None:
            self._jwks_uri = self._discover()
        try:
            document = json.loads(self._get(self._jwks_uri, self._timeout))
        except ValueError:
            raise AuthError("the issuer's key set is not valid JSON") from None
        entries = document.get("keys") if isinstance(document, dict) else None
        if not isinstance(entries, list):
            raise AuthError("the issuer's key set has no keys")
        keys: dict[str, dict[str, Any]] = {}
        for entry in entries:
            if isinstance(entry, dict) and isinstance(entry.get("kid"), str):
                keys[entry["kid"]] = entry
            elif isinstance(entry, dict) and len(entries) == 1:
                keys[""] = entry  # a single key without kid
        self._keys = keys
        self._fetched_at = self._clock()

    def _key_for(self, kid: str | None) -> dict[str, Any]:
        name = kid if kid is not None else ""
        with self._lock:
            now = self._clock()
            stale = self._fetched_at is None or now - self._fetched_at >= self._ttl
            if stale or name not in self._keys:
                recent = (
                    self._last_attempt is not None and now - self._last_attempt < self._min_interval
                )
                if not recent:
                    self._refresh()
                elif stale:
                    raise AuthError("the issuer's keys are expired and could not be refreshed")
            key = self._keys.get(name)
        if key is None:
            raise AuthError("the token is signed with an unknown key")
        return key

    # Token -----------------------------------------------------------------------------------

    def verify(self, token: str) -> Identity:
        """Return the :class:`Identity` of a valid token, or raise :class:`AuthError`."""
        jwt = self._jwt
        if not isinstance(token, str) or not token or len(token.encode()) > MAX_TOKEN_BYTES:
            raise AuthError("not a valid access token")
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError:
            raise AuthError("not a valid JWT") from None
        alg = header.get("alg")
        if alg not in self.algorithms:  # also rejects "none" and every HS* algorithm
            raise AuthError("the token's algorithm is not allowed")
        kid = header.get("kid")
        if kid is not None and not isinstance(kid, str):
            raise AuthError("not a valid JWT")
        jwk = self._key_for(kid)
        if jwk.get("kty") != _KEY_TYPE.get(alg[:2]) or jwk.get("use") not in (None, "sig"):
            raise AuthError("the key does not match the token's algorithm")
        if jwk.get("alg") not in (None, alg):
            raise AuthError("the key does not match the token's algorithm")
        try:
            key = jwt.PyJWK.from_dict(jwk).key
            if jwk["kty"] == "RSA" and getattr(key, "key_size", MIN_RSA_BITS) < MIN_RSA_BITS:
                raise AuthError("the issuer's RSA key is too small")
            claims = jwt.decode(
                token,
                key=key,
                algorithms=[alg],
                audience=self.audience,
                issuer=self.issuer,
                leeway=self.leeway,
                options={"require": ["exp", "iss", "aud", "sub"]},
            )
        except AuthError:
            raise
        except jwt.PyJWTError as exc:
            raise AuthError(f"invalid token: {type(exc).__name__}") from None
        subject = claims.get("sub")
        exp = claims.get("exp")
        if not isinstance(subject, str) or not subject or isinstance(exp, bool):
            raise AuthError("invalid token: sub or exp")
        return Identity(
            issuer=self.issuer, subject=subject, claims=dict(claims), expires_at=int(exp)
        )


# Claims -> context ---------------------------------------------------------------------------


def validate_context_from_claims(mapping: Mapping[str, str]) -> dict[str, str]:
    """Check a ``context_from_claims`` mapping and return it. Raises :class:`PolicyError`.

    Keys are context paths (``user.tenant_id``) or ``role``; values are claim names.
    """
    if not isinstance(mapping, Mapping):
        raise PolicyError("context_from_claims must map context paths to claim names")
    clean: dict[str, str] = {}
    for path, claim in mapping.items():
        if not isinstance(path, str) or not _TARGET.match(path):
            raise PolicyError(
                f"context_from_claims key {path!r} must be a path such as user.tenant_id, or role"
            )
        if not isinstance(claim, str) or not claim.strip():
            raise PolicyError(f"context_from_claims[{path!r}] must be a non-empty claim name")
        clean[path] = claim
    if "role" in clean and any(p.startswith("role.") for p in clean):
        raise PolicyError("context_from_claims: role is the role claim, it can't be a prefix")
    return clean


def _claim(claims: Mapping[str, Any], name: str) -> Any:
    if name in claims:  # exact first: claim names may be URLs with dots
        return claims[name]
    node: Any = claims
    for part in name.split("."):
        if not isinstance(node, Mapping) or part not in node:
            return None
        node = node[part]
    return node


def _usable(value: Any) -> Any:
    """A scalar or a non-empty list of scalars; anything else counts as missing."""
    scalar = (str, int, float)
    if isinstance(value, bool):
        return value
    if isinstance(value, scalar):
        return value if value != "" else None
    if (
        isinstance(value, list)
        and value
        and all(isinstance(v, scalar) and not isinstance(v, bool) and v != "" for v in value)
    ):
        return list(value)
    return None


def claims_to_context(
    mapping: Mapping[str, str], claims: Mapping[str, Any]
) -> tuple[dict[str, Any], str | None]:
    """Build the guard context and the role from the claims of a verified token.

    A claim that is absent, empty or not a scalar (or list of scalars) is left out, so a row
    filter that needs it fails closed with ``missing_context``. Only ``mapping`` decides which
    claims become context; nothing else, and nothing from the model, ever does.
    """
    context: dict[str, Any] = {}
    role: str | None = None
    for path, claim in mapping.items():
        value = _usable(_claim(claims, claim))
        if value is None:
            continue
        if path == "role":
            if isinstance(value, str):
                role = value
            continue
        node = context
        *parents, leaf = path.split(".")
        for part in parents:
            child = node.setdefault(part, {})
            if not isinstance(child, dict):
                break
            node = child
        else:
            node[leaf] = value
    return context, role
