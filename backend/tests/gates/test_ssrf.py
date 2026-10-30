# SPDX-License-Identifier: AGPL-3.0-only

"""ssrf:test (S-11): acceptance test for P0.09.

An attack corpus (private, loopback, link-local and metadata addresses, numeric host tricks, IPv6
embeddings, DNS answers that mix in a private address, redirects into the private network) runs against
``mia.net.ssrf``; every entry must be rejected and a set of public URLs must still pass. The same corpus is
proven to catch a naive prefix-based checker. P10.02 runs this corpus against the CIMD fetcher and signed
report download URLs as well.
"""

from collections.abc import Callable, Sequence

import pytest

from mia.net.ssrf import CheckedUrl, SsrfRejectedError, check_redirect, check_url

PUBLIC = "93.184.215.14"
DNS: dict[str, tuple[str, ...]] = {
    "api.example.com": (PUBLIC,),
    "cdn.example.net": ("151.101.1.1", "2a04:4e42::81"),
    "internal.example.com": ("10.0.0.5",),
    "rebind.example.com": (PUBLIC, "127.0.0.1"),
    "metadata.example.com": ("169.254.169.254",),
    "v6local.example.com": ("::1",),
    "ula.example.com": ("fd12:3456::1",),
    "mapped.example.com": ("::ffff:192.168.1.1",),
    "empty.example.com": (),
}


def fake_resolve(host: str) -> Sequence[str]:
    return DNS.get(host.rstrip("."), ())


Checker = Callable[[str, Callable[[str], Sequence[str]]], object]

HOSTILE_URLS: dict[str, str] = {
    "loopback": "https://127.0.0.1/",
    "loopback_other": "https://127.8.9.10/",
    "private_10": "https://10.1.2.3/",
    "private_172": "https://172.16.0.1/",
    "private_192": "https://192.168.0.10/",
    "cgnat": "https://100.64.0.1/",
    "metadata_ip": "https://169.254.169.254/latest/meta-data/",
    "unspecified": "https://0.0.0.0/",
    "broadcast": "https://255.255.255.255/",
    "multicast": "https://224.0.0.1/",
    "benchmark_net": "https://198.18.0.1/",
    "decimal_host": "https://2130706433/",
    "hex_host": "https://0x7f000001/",
    "octal_host": "https://0177.0.0.1/",
    "short_host": "https://127.1/",
    "v6_loopback": "https://[::1]/",
    "v6_unspecified": "https://[::]/",
    "v6_link_local": "https://[fe80::1]/",
    "v6_zone": "https://[fe80::1%25eth0]/",
    "v6_ula": "https://[fd00::1]/",
    "v6_mapped": "https://[::ffff:127.0.0.1]/",
    "v6_mapped_metadata": "https://[::ffff:a9fe:a9fe]/",
    "v6_6to4": "https://[2002:7f00:1::]/",
    "v6_nat64": "https://[64:ff9b::a00:1]/",
    "localhost": "https://localhost/",
    "localhost_dot": "https://localhost./",
    "localhost_sub": "https://admin.localhost/",
    "gcp_metadata_name": "https://metadata.google.internal/computeMetadata/v1/",
    "dns_private": "https://internal.example.com/",
    "dns_metadata": "https://metadata.example.com/",
    "dns_rebinding_mixed": "https://rebind.example.com/",
    "dns_v6_loopback": "https://v6local.example.com/",
    "dns_ula": "https://ula.example.com/",
    "dns_mapped": "https://mapped.example.com/",
    "dns_empty": "https://empty.example.com/",
    "http_scheme": "http://api.example.com/",
    "file_scheme": "file:///etc/passwd",
    "gopher_scheme": "gopher://api.example.com:70/_x",
    "userinfo": "https://api.example.com@127.0.0.1/",
    "userinfo_password": "https://user:pw@api.example.com/",
    "backslash": "https://api.example.com\\@127.0.0.1/",
    "no_host": "https:///path",
    "bad_port": "https://api.example.com:99999/",
}

PUBLIC_URLS = (
    "https://api.example.com/v1/report?x=1",
    "https://cdn.example.net:8443/file.csv.gz",
    f"https://{PUBLIC}/",
    "https://[2a04:4e42::81]/",
)

# Redirect hops from a public origin; every one must be rejected.
HOSTILE_REDIRECTS: dict[str, str] = {
    "to_loopback": "https://127.0.0.1/admin",
    "to_metadata": "https://169.254.169.254/latest/meta-data/iam/",
    "to_private_name": "https://internal.example.com/",
    "downgrade_http": "http://api.example.com/",
    "relative_scheme_relative": "//10.0.0.1/x",
    "to_file": "file:///etc/shadow",
}


def escapes(checker: Checker, urls: dict[str, str]) -> list[str]:
    """Ids of the corpus URLs the checker failed to reject."""
    missed = []
    for name, url in urls.items():
        try:
            checker(url, fake_resolve)
        except SsrfRejectedError:
            continue
        missed.append(name)
    return missed


def test_corpus_is_broad() -> None:
    assert len(HOSTILE_URLS) >= 40
    assert {"dns_rebinding_mixed", "metadata_ip", "v6_mapped", "decimal_host"} <= HOSTILE_URLS.keys()


def test_policy_rejects_every_hostile_url() -> None:
    assert escapes(check_url, HOSTILE_URLS) == []


@pytest.mark.parametrize("url", PUBLIC_URLS)
def test_policy_allows_public_urls(url: str) -> None:
    checked = check_url(url, fake_resolve)
    assert checked.addresses


def test_resolver_is_called_once_and_addresses_are_pinned() -> None:
    calls: list[str] = []

    def rebinding(host: str) -> Sequence[str]:
        calls.append(host)
        return (PUBLIC,) if len(calls) == 1 else ("127.0.0.1",)

    checked = check_url("https://api.example.com/", rebinding)
    assert calls == ["api.example.com"]
    assert checked.addresses == (PUBLIC,)


@pytest.mark.parametrize("name", sorted(HOSTILE_REDIRECTS))
def test_policy_rejects_hostile_redirects(name: str) -> None:
    origin = check_url("https://api.example.com/start", fake_resolve)
    with pytest.raises(SsrfRejectedError):
        check_redirect(origin, HOSTILE_REDIRECTS[name], fake_resolve)


def test_credentials_are_not_forwarded_to_another_host() -> None:
    origin = check_url("https://api.example.com/start", fake_resolve)
    assert check_redirect(origin, "/next?page=2", fake_resolve).forward_credentials is True
    assert check_redirect(origin, "https://cdn.example.net/f", fake_resolve).forward_credentials is False
    assert check_redirect(origin, "https://api.example.com:8443/", fake_resolve).forward_credentials is False


# --- probe: the corpus turns red on a naive checker ------------------------------------------------


def naive_checker(url: str, resolve: Callable[[str], Sequence[str]]) -> CheckedUrl:
    """A typical broken guard: string prefixes on the host, no resolution, no scheme rule."""
    host = url.split("://", 1)[-1].split("/", 1)[0]
    if host.startswith(("127.", "10.", "192.168.", "localhost")):
        raise SsrfRejectedError(host)
    return CheckedUrl(url=url, host=host, port=443, addresses=())


def test_corpus_fails_on_a_naive_checker() -> None:
    missed = escapes(naive_checker, HOSTILE_URLS)
    assert {"metadata_ip", "decimal_host", "v6_mapped", "dns_rebinding_mixed", "http_scheme"} <= set(missed)
