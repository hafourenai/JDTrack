"""Strict DJKA entry points and metadata-only HLS inspection. No network I/O."""
import ipaddress
import re
from urllib.parse import urljoin, urlsplit

from backend.api.cctv import MAX_MANIFEST_BYTES, URI_ATTR_RE, UpstreamFetchError, rewrite_hls_manifest

PROVIDER = "djka_trafiklive"
ROOT = "https://trafik.live/api/djka/"
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
TYPES = {"application/vnd.apple.mpegurl", "application/x-mpegurl", "audio/mpegurl", "audio/x-mpegurl"}


def stream_url(slug: str) -> str:
    if not isinstance(slug, str) or len(slug) > 100 or not SLUG.fullmatch(slug):
        raise ValueError("Invalid DJKA slug")
    return f"{ROOT}{slug}/stream.m3u8"


def parse_url(url: str) -> str:
    if not isinstance(url, str):
        raise ValueError("Invalid DJKA URL")
    slug = url.removeprefix(ROOT).removesuffix("/stream.m3u8")
    if stream_url(slug) != url:
        raise ValueError("Invalid DJKA URL")
    return slug


def allowed_hosts(entries):
    result = set()
    for host in entries:
        if not isinstance(host, str) or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", host):
            raise ValueError("Expected an exact public hostname")
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            raise ValueError("IP hosts forbidden")
        if host.endswith((".local", ".internal", ".localhost")):
            raise ValueError("Internal host")
        result.add(host)
    return result


def provider_tag(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,47}", value):
        raise ValueError("Invalid provider tag")
    return value


def validate_candidate(url, hosts):
    hosts = allowed_hosts(hosts)
    if not isinstance(url, str) or not url.isascii() or not url.isprintable() or "\\" in url:
        raise ValueError("Invalid URL")
    p = urlsplit(url)
    if (p.scheme != "https" or p.netloc not in hosts or p.query or p.fragment
            or "%" in p.path or ".." in p.path.split("/") or not p.path.endswith(".m3u8")):
        raise ValueError("Unlisted or unsafe stream URL")
    from backend.cctv_security import validate_upstream_url
    validate_upstream_url(url)
    return p


def display_host(ref: str) -> str | None:
    """Report only a syntactically ordinary hostname, never userinfo, paths or queries."""
    try:
        host = urlsplit(ref).hostname or ""
    except ValueError:
        return None
    return host if re.fullmatch(r"[a-z0-9.-]{1,253}", host) else None


def inspect_playlist(url: str, body: bytes, mime: str, *, hosts=None) -> tuple[dict, str | None]:
    """Return safe report fields and a separate, transient HEAD target."""
    slug = parse_url(url) if hosts is None else validate_candidate(url, hosts).path.rsplit("/", 1)[-1][:-5]
    if len(body) > MAX_MANIFEST_BYTES or mime.partition(";")[0].strip().lower() not in TYPES:
        raise ValueError("Unexpected playlist size or MIME type")
    text = body.decode("utf-8-sig")
    lines = text.splitlines()
    if not lines or lines[0] != "#EXTM3U":
        raise ValueError("Missing HLS header")
    variants, segments, refs = [], [], []
    pending = None
    for raw in lines[1:]:
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            if line.startswith(("#EXTINF:", "#EXT-X-STREAM-INF:")):
                if pending is not None or not line.partition(":")[2]:
                    raise ValueError("Missing HLS URI")
                attrs = line.partition(":")[2]
                if line.startswith("#EXTINF:"):
                    if not re.match(r"[0-9]+(?:\.[0-9]+)?,", attrs):
                        raise ValueError("Invalid segment duration")
                    pending = segments
                else:
                    if not re.search(r"(?:^|,)BANDWIDTH=[1-9][0-9]*(?:,|$)", attrs):
                        raise ValueError("Missing variant bandwidth")
                    pending = variants
            elif line == "#EXTM3U":
                raise ValueError("Repeated header")
            refs.extend(URI_ATTR_RE.findall(line))
        else:
            if pending is None:
                raise ValueError("Unclassified URI")
            pending.append(line)
            refs.append(line)
            pending = None
    if pending is not None or bool(segments) == bool(variants):
        raise ValueError("Expected a master or media playlist")

    hosts = set()
    compatible = True
    for ref in refs:
        parts = urlsplit(ref)
        if parts.netloc:
            host = display_host(ref)
            if host and host != urlsplit(url).hostname:
                hosts.add(host)
        if ("%" in parts.path or ".." in parts.path.split("/") or "\\" in ref
                or any(ord(ch) < 33 for ch in ref) or parts.fragment):
            compatible = False
    try:
        rewrite_hls_manifest(text, url, f"cam-djka-{slug}")
    except UpstreamFetchError:
        compatible = False
    report = {
        "kind": "media" if segments else "master",
        "segments": len(segments), "variants": len(variants),
        "query_present": any("?" in ref for ref in refs),
        "external_hosts": sorted(hosts)[:10], "proxy_compatible": compatible,
    }
    target = urljoin(url, segments[0]) if segments and compatible else None
    if target and not target.startswith(url.rsplit("/", 1)[0] + "/"):
        raise ValueError("Unexpected segment origin")
    return report, target
