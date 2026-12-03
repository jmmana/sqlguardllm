"""OIDC token verification and claims to context (#218). No network: the issuer is a fake."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any

import pytest

jwt = pytest.importorskip("jwt")
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec, rsa  # noqa: E402

from sqlguardllm import Policy, PolicyError  # noqa: E402
from sqlguardllm.auth import (  # noqa: E402
    AuthError,
    OIDCVerifier,
    claims_to_context,
)

ISSUER = "https://auth.example.com/realms/acme"
AUDIENCE = "https://mcp.example.com/mcp"


def new_key() -> Any:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


KEY = new_key()
OTHER = new_key()


def jwk_of(key: Any, kid: str, **extra: Any) -> dict[str, Any]:
    data = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    return {**data, "kid": kid, "use": "sig", "alg": "RS256", **extra}


class Issuer:
    """A fake issuer: serves discovery and keys, and counts the fetches."""

    def __init__(self, *keys: dict[str, Any]) -> None:
        self.keys = list(keys)
        self.calls: list[str] = []

    def get(self, url: str, timeout: float) -> bytes:
        self.calls.append(url)
        if url.endswith("/.well-known/openid-configuration"):
            return json.dumps({"issuer": ISSUER, "jwks_uri": f"{ISSUER}/certs"}).encode()
        return json.dumps({"keys": self.keys}).encode()

    @property
    def key_fetches(self) -> int:
        return sum(1 for call in self.calls if call.endswith("/certs"))


def claims(**overrides: Any) -> dict[str, Any]:
    now = int(time.time())
    base: dict[str, Any] = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": "user-1",
        "exp": now + 600,
        "iat": now,
        "org_id": 7,
    }
    base.update(overrides)
    return {k: v for k, v in base.items() if v is not None}


def sign(
    payload: dict[str, Any], key: Any = KEY, kid: str | None = "k1", alg: str = "RS256"
) -> str:
    headers = {"kid": kid} if kid else {}
    return str(jwt.encode(payload, key, algorithm=alg, headers=headers))


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def verifier(issuer: Issuer | None = None, **options: Any) -> tuple[OIDCVerifier, Issuer, Clock]:
    issuer = issuer or Issuer(jwk_of(KEY, "k1"))
    clock = Clock()
    options.setdefault("clock", clock)
    return OIDCVerifier(ISSUER, AUDIENCE, http_get=issuer.get, **options), issuer, clock


def test_a_valid_token_gives_an_identity() -> None:
    v, _, _ = verifier()
    identity = v.verify(sign(claims()))
    assert identity.subject == "user-1" and identity.claims["org_id"] == 7
    assert identity.key == f"{ISSUER}|user-1"


def test_the_audience_may_be_one_of_several() -> None:
    v, _, _ = verifier()
    assert v.verify(sign(claims(aud=["other", AUDIENCE])))


def test_a_bad_signature_is_rejected() -> None:
    v, _, _ = verifier()
    with pytest.raises(AuthError):
        v.verify(sign(claims(), key=OTHER))  # same kid, signed by a different key


def test_a_tampered_payload_is_rejected() -> None:
    v, _, _ = verifier()
    head, _, sig = sign(claims()).split(".")
    forged = base64.urlsafe_b64encode(json.dumps(claims(org_id=99)).encode()).rstrip(b"=")
    with pytest.raises(AuthError):
        v.verify(f"{head}.{forged.decode()}.{sig}")


def test_a_wrong_issuer_is_rejected() -> None:
    v, _, _ = verifier()
    with pytest.raises(AuthError):
        v.verify(sign(claims(iss="https://evil.example.com")))


def test_a_wrong_audience_is_rejected() -> None:
    v, _, _ = verifier()
    with pytest.raises(AuthError):
        v.verify(sign(claims(aud="https://another-api.example.com")))


def test_an_expired_token_is_rejected_and_skew_is_bounded() -> None:
    v, _, _ = verifier(leeway=30)
    with pytest.raises(AuthError):
        v.verify(sign(claims(exp=int(time.time()) - 600)))
    assert v.verify(sign(claims(exp=int(time.time()) - 10)))  # inside the skew
    with pytest.raises(ValueError):
        OIDCVerifier(ISSUER, AUDIENCE, leeway=301)


def test_a_token_not_yet_valid_is_rejected() -> None:
    v, _, _ = verifier(leeway=30)
    with pytest.raises(AuthError):
        v.verify(sign(claims(nbf=int(time.time()) + 600)))


@pytest.mark.parametrize("missing", ["exp", "iss", "aud", "sub"])
def test_a_token_without_a_required_claim_is_rejected(missing: str) -> None:
    v, _, _ = verifier()
    payload = claims()
    del payload[missing]
    with pytest.raises(AuthError):
        v.verify(sign(payload))


def test_alg_none_is_rejected() -> None:
    v, _, _ = verifier()

    def part(data: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()

    token = f"{part({'alg': 'none', 'typ': 'JWT', 'kid': 'k1'})}.{part(claims())}."
    with pytest.raises(AuthError, match="algorithm"):
        v.verify(token)


def test_hs256_signed_with_the_public_key_is_rejected() -> None:
    """The classic confusion: HMAC with the issuer's public key as the secret."""
    v, _, _ = verifier()
    public_pem = KEY.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )

    def part(data: dict[str, Any]) -> bytes:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=")

    signing = part({"alg": "HS256", "typ": "JWT", "kid": "k1"}) + b"." + part(claims())
    sig = base64.urlsafe_b64encode(hmac.new(public_pem, signing, hashlib.sha256).digest())
    with pytest.raises(AuthError, match="algorithm"):
        v.verify((signing + b"." + sig.rstrip(b"=")).decode())


def test_symmetric_algorithms_can_not_be_enabled() -> None:
    for alg in ("HS256", "none"):
        with pytest.raises(ValueError):
            OIDCVerifier(ISSUER, AUDIENCE, algorithms=[alg])


def test_an_ec_token_needs_an_ec_key() -> None:
    v, _, _ = verifier(algorithms=("RS256", "ES256"))
    ec_key = ec.generate_private_key(ec.SECP256R1())
    with pytest.raises(AuthError):  # kid k1 is an RSA key
        v.verify(sign(claims(), key=ec_key, alg="ES256"))


def test_key_rotation_refetches_once_for_an_unknown_kid() -> None:
    v, issuer, clock = verifier()
    v.verify(sign(claims()))
    assert issuer.key_fetches == 1
    issuer.keys = [jwk_of(KEY, "k1"), jwk_of(OTHER, "k2")]  # the issuer rotated
    clock.now += 31  # past the minimum interval
    assert v.verify(sign(claims(), key=OTHER, kid="k2"))
    assert issuer.key_fetches == 2


def test_forged_kids_can_not_hammer_the_issuer() -> None:
    v, issuer, clock = verifier(min_refetch_interval=30)
    v.verify(sign(claims()))
    clock.now += 31
    for n in range(20):
        with pytest.raises(AuthError, match="unknown key"):
            v.verify(sign(claims(), key=OTHER, kid=f"forged-{n}"))
    assert issuer.key_fetches == 2  # the first fetch, plus one for all 20 unknown kids
    clock.now += 31
    with pytest.raises(AuthError):
        v.verify(sign(claims(), key=OTHER, kid="forged-late"))
    assert issuer.key_fetches == 3


def test_the_key_set_is_cached_until_it_expires() -> None:
    v, issuer, clock = verifier(jwks_ttl=100, min_refetch_interval=10)
    for _ in range(5):
        v.verify(sign(claims()))
    assert issuer.key_fetches == 1
    clock.now += 101
    v.verify(sign(claims()))
    assert issuer.key_fetches == 2


def test_when_the_issuer_is_down_expired_keys_are_not_trusted() -> None:
    v, _issuer, clock = verifier(jwks_ttl=100)
    v.verify(sign(claims()))

    def down(url: str, timeout: float) -> bytes:
        raise AuthError("cannot fetch")

    v._get = down
    clock.now += 101
    with pytest.raises(AuthError):
        v.verify(sign(claims()))


def test_discovery_must_name_the_configured_issuer() -> None:
    class Wrong(Issuer):
        def get(self, url: str, timeout: float) -> bytes:
            if url.endswith("openid-configuration"):
                return json.dumps({"issuer": "https://evil.example.com", "jwks_uri": "x"}).encode()
            return super().get(url, timeout)

    v, _, _ = verifier(Wrong(jwk_of(KEY, "k1")))
    with pytest.raises(AuthError, match="issuer"):
        v.verify(sign(claims()))


def test_issuer_and_keys_need_https_except_on_localhost() -> None:
    with pytest.raises(ValueError):
        OIDCVerifier("http://auth.example.com", AUDIENCE)
    with pytest.raises(ValueError):
        OIDCVerifier(ISSUER, AUDIENCE, jwks_uri="http://keys.example.com/certs")
    OIDCVerifier("http://127.0.0.1:8080/realm", AUDIENCE)


def test_garbage_is_rejected_and_errors_never_hold_the_token() -> None:
    v, _, _ = verifier()
    for bad in ("", "abc", "a.b.c", "x" * 20000):
        with pytest.raises(AuthError):
            v.verify(bad)
    token = sign(claims(), key=OTHER)
    with pytest.raises(AuthError) as info:
        v.verify(token)
    assert token not in str(info.value) and token.split(".")[2] not in str(info.value)


# claims -> context ---------------------------------------------------------------------------


MAPPING = {"user.tenant_id": "org_id", "user.branches": "branches", "role": "role"}


def test_claims_become_context_and_role() -> None:
    context, role = claims_to_context(
        MAPPING, {"org_id": 7, "branches": [1, 2], "role": "analyst", "other": "x"}
    )
    assert context == {"user": {"tenant_id": 7, "branches": [1, 2]}} and role == "analyst"


def test_a_missing_or_unusable_claim_is_left_out() -> None:
    context, role = claims_to_context(
        MAPPING, {"org_id": {"nested": 1}, "branches": [], "role": ["a", "b"]}
    )
    assert context == {} and role is None


def test_claim_names_can_be_urls_or_nested_paths() -> None:
    mapping = {"user.tenant_id": "https://example.com/org", "user.team": "realm.team"}
    claims_ = {"https://example.com/org": "acme", "realm": {"team": "red"}}
    assert claims_to_context(mapping, claims_)[0] == {"user": {"tenant_id": "acme", "team": "red"}}


def test_context_from_claims_is_validated_in_the_policy() -> None:
    policy = Policy(dialect="postgres", context_from_claims={"user.tenant_id": "org_id"})
    assert dict(policy.context_from_claims) == {"user.tenant_id": "org_id"}
    for bad in ({"user tenant": "x"}, {"user.id": ""}, {"1x": "a"}, {"user.": "a"}):
        with pytest.raises(PolicyError):
            Policy(dialect="postgres", context_from_claims=bad)
