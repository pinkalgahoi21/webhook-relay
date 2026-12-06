"""Configuration regression checks for edge proxy metrics isolation (NEW-01)."""
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CADDYFILE = REPO_ROOT / "webhook-relay" / "Caddyfile"
NGINX_CONF = REPO_ROOT / "frontend" / "nginx.conf"


def test_caddyfile_blocks_metrics_inside_mutually_exclusive_handle_before_api():
    text = CADDYFILE.read_text(encoding="utf-8")
    assert "@metrics path /metrics /metrics/* /api/metrics /api/metrics/*" in text

    # Bare top-level `respond @metrics` evaluates after `handle`/`handle_path` in Caddy v2;
    # metrics must sit inside a `handle @metrics { respond "Forbidden" 403 }` block declared
    # ahead of `handle_path /api/*` and the SPA fallback `handle`.
    metrics_handle = re.search(
        r"handle\s+@metrics\s*\{[^}]*respond\s+\"Forbidden\"\s+403[^}]*\}",
        text,
        re.DOTALL,
    )
    assert metrics_handle is not None, "Caddyfile must block @metrics inside `handle @metrics`"

    api_pos = text.index("handle_path /api/*")
    backend_pos = text.index("handle @backend_routes")
    spa_pos = text.rindex("\n    handle {")
    assert metrics_handle.start() < api_pos < backend_pos < spa_pos

    # Preserve TLS domain, API/backend routes, security headers, and compression.
    assert "/health" in text
    assert "reverse_proxy api:8000" in text
    assert "reverse_proxy frontend:80" in text
    assert "Strict-Transport-Security" in text


def test_nginx_conf_denies_api_metrics_before_api_proxy():
    text = NGINX_CONF.read_text(encoding="utf-8")
    exact_pos = text.index("location = /api/metrics")
    prefix_pos = text.index("location ^~ /api/metrics/")
    proxy_pos = text.index("location /api/")
    assert exact_pos < proxy_pos
    assert prefix_pos < proxy_pos
    assert "return 403;" in text[exact_pos:proxy_pos]
    assert "return 403;" in text[prefix_pos:proxy_pos]
    assert "location /health" in text
