"""G6 dashboard probe: prove the real SPA is served and authenticated.

Unlike the old iframe-count check, this follows the browser path:

  Gibbon login -> MSOE module -> /alchemist/app/ iframe with SSO assertion
  -> assertion exchange -> authenticated /me and /sis/status -> SPA assets

Run from the host (default) or inside the compose network:

  python3 probe_dashboard.py
  MSOE_GIBBON_BASE=http://gibbon_app python3 probe_dashboard.py

Exits non-zero if any assertion fails.
"""
import http.cookiejar
import json
import os
import re
import sys
import urllib.parse
import urllib.request

BASE = os.environ.get("MSOE_GIBBON_BASE", "").rstrip("/")
if not BASE:
    for candidate in ("http://127.0.0.1:8080", "http://gibbon_app"):
        try:
            with urllib.request.urlopen(candidate + "/login.php", timeout=3) as probe:
                probe.read(1)
        except Exception:
            continue
        BASE = candidate
        break
    else:
        BASE = "http://127.0.0.1:8080"
USER = os.environ.get("MSOE_GIBBON_USER", "msoe_admin")
PASS = os.environ.get("MSOE_GIBBON_PASSWORD", "msoe_admin_2026")

cj = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
failures = []


def check(label: str, ok: bool, detail: str = "") -> None:
    print(("PASS  " if ok else "FAIL  ") + label + (f" [{detail}]" if detail else ""))
    if not ok:
        failures.append(label)


def get(path: str) -> tuple[int, dict, str]:
    response = opener.open(BASE + path, timeout=30)
    return response.status, dict(response.headers), response.read().decode("utf-8", "replace")


def title_of(html: str) -> str:
    match = re.search(r"<title>(.*?)</title>", html, re.I | re.S)
    return match.group(1).strip() if match else "(none)"


def header(headers: dict, name: str) -> str:
    for key, value in headers.items():
        if key.lower() == name.lower():
            return value
    return ""


# 1. Gibbon login -----------------------------------------------------------
status, _, login_html = get("/login.php")
hidden = {}
for tag in re.findall(r"<input\b[^>]*>", login_html, re.I):
    if not re.search(r'type=["\']hidden["\']', tag, re.I):
        continue
    name = re.search(r'name=["\']([^"\']+)["\']', tag, re.I)
    if not name:
        continue
    value = re.search(r'value=["\']([^"\']*)["\']', tag, re.I)
    hidden[name.group(1)] = value.group(1) if value else ""

print("LOGIN", status, "title:", title_of(login_html))
body = urllib.parse.urlencode({
    "username": USER,
    "password": PASS,
    "loginFormSubmitted": "Y",
    **hidden,
}).encode()
request = urllib.request.Request(
    BASE + "/login.php",
    data=body,
    headers={"Content-Type": "application/x-www-form-urlencoded"},
)
response = opener.open(request, timeout=30)
home_html = response.read().decode("utf-8", "replace")
final_url = response.geturl()
print("AFTER LOGIN HTTP", response.status, "URL", final_url)
print("LOGIN FAILED?", "loginReturn=fail" in (final_url + home_html))
print("HOME TITLE:", title_of(home_html))
print("HOME has MSOE Dashboard menu?", "MSOE Dashboard" in home_html)
check("Gibbon login", "loginReturn=fail" not in final_url + home_html,
      final_url.split("?")[-1][:80])
check("Gibbon home shows MSOE Dashboard", "MSOE Dashboard" in home_html)

# 2. Module page embeds the SPA, not a status-page iframe -------------------
module = urllib.parse.quote("/modules/MSOE Dashboard/msoeDashboard.php", safe="")
status, _, page = get("/index.php?q=" + module)
print()
print("DASHBOARD HTTP", status, "title:", title_of(page))
print("  access denied?", "do not have access" in page.lower())
check("Dashboard page HTTP 200", status == 200, str(status))
check("Dashboard access granted", "do not have access" not in page.lower())
tag = re.search(r"<iframe\b[^>]*class=[\"']msoe-dashboard-frame[\"'][^>]*>", page, re.I)
src = re.search(r'src=["\']([^"\']+)["\']', tag.group(0), re.I) if tag else None
iframe_src = src.group(1).replace("&amp;", "&") if src else ""
check("SPA iframe present", bool(iframe_src), iframe_src[:90])
check("SPA iframe targets /alchemist/app/", iframe_src.startswith("/alchemist/app/"))
check("SPA iframe carries SSO assertion", "#gibbon=" in iframe_src)
check("Module HTML contains no demo API key", "demo-api-key" not in page)
check("Module HTML contains no X-API-Key header", "X-API-Key" not in page)

# 3. Exchange the assertion exactly as the SPA does -------------------------
fragment = urllib.parse.urlsplit(iframe_src).fragment
assertion = urllib.parse.unquote(fragment.split("gibbon=", 1)[1]) if "gibbon=" in fragment else ""
check("SSO assertion extracted", bool(assertion))

exchange = urllib.request.Request(
    BASE + "/alchemist/api/v1/auth/gibbon",
    data=json.dumps({"assertion": assertion}).encode(),
    headers={"Content-Type": "application/json"},
)
exchange_response = opener.open(exchange, timeout=30)
exchange_body = json.loads(exchange_response.read().decode("utf-8"))
cookie = header(dict(exchange_response.headers), "Set-Cookie")
check("Assertion exchange OK", exchange_body.get("status") == "OK")
check("Session cookie is HttpOnly", "HttpOnly" in cookie)
check("Session role is admin", exchange_body.get("user", {}).get("role") == "admin",
      str(exchange_body.get("user", {}).get("role")))

# 4. Authenticated SPA API calls -------------------------------------------
status, _, me_raw = get("/alchemist/api/v1/me")
me = json.loads(me_raw)
check("/me HTTP 200 with session", status == 200 and me.get("auth_kind") == "session",
      str(me.get("auth_kind")))
check("/me returns the Gibbon person", bool(me.get("user", {}).get("person_id")))

status, _, sis_raw = get("/alchemist/api/v1/sis/status")
sis = json.loads(sis_raw)
check("/sis/status HTTP 200", status == 200)
check("/sis/status reports OK", sis.get("status") == "OK", str(sis.get("status")))
check("/sis/status tables ready", bool(sis.get("tables")) and all(sis["tables"].values()))
check("/sis/status includes sync health", isinstance(sis.get("sync"), dict))

# 5. SPA shell, assets, and framing headers --------------------------------
status, headers, spa_html = get("/alchemist/app/")
check("SPA shell HTTP 200", status == 200, str(status))
check("SPA shell has React root", 'id="root"' in spa_html)
check("SPA shell has no API key", "demo-api-key" not in spa_html)
script = re.search(r'<script\b[^>]*src=["\']([^"\']+)["\']', spa_html, re.I)
asset_url = urllib.parse.urljoin(BASE + "/alchemist/app/", script.group(1)) if script else ""
check("SPA shell references a bundled asset", bool(asset_url), asset_url)
if asset_url:
    with urllib.request.urlopen(asset_url, timeout=30) as asset_response:
        asset = asset_response.read()
        asset_type = asset_response.headers.get("Content-Type", "")
    check("SPA asset serves JavaScript", len(asset) > 1000 and "javascript" in asset_type.lower(),
          f"{len(asset)} bytes, {asset_type}")

csp = header(headers, "Content-Security-Policy")
check("SPA sets CSP frame-ancestors", "frame-ancestors" in csp, csp)
check("SPA omits X-Frame-Options", not header(headers, "X-Frame-Options"))

print()
if failures:
    print(f"RESULT: FAIL ({len(failures)}): " + "; ".join(failures))
    sys.exit(1)
print("RESULT: PASS")
