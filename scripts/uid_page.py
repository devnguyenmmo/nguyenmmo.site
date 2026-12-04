import re
from urllib.parse import parse_qs, urlparse
from curl_cffi.requests import Session

url = "https://www.facebook.com/1488156743048801"

cookies = ""

headers = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.5",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "DPR": "0.6666666666666",
    "sec-ch-prefers-color-scheme": "dark",
    "sec-ch-ua": '"Chromium";v="148", "Google Chrome";v="148", "Not/A)Brand";v="99"',
    "sec-ch-ua-full-version-list": '"Chromium";v="148.0.7778.168", "Google Chrome";v="148.0.7778.168", "Not/A)Brand";v="99.0.0.0"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-model": '""',
    "sec-ch-ua-platform": '"Windows"',
    "sec-ch-ua-platform-version": '"19.0.0"',
    "upgrade-insecure-requests": "1",
    "viewport-width": "1343",
}

session = Session(impersonate="chrome")
session.headers.update(headers)
session.headers["Cookie"] = cookies

response = session.get(url, allow_redirects=False)

if response.status_code == 301 or response.status_code == 302:
    redirect_url = response.headers.get("Location", "")
    parsed = urlparse(redirect_url)
    params = parse_qs(parsed.query)

    if "/photo/" in redirect_url:
        response2 = session.get(redirect_url, allow_redirects=False)
        html = response2.text
        owner_match = re.search(r'"owner"\s*:\s*\{[^}]*"id"\s*:\s*"(\d+)"', html)
        uid = owner_match.group(1) if owner_match else ""
    else:
        uid = params.get("id", [""])[0]
        if not uid:
            uid = params.get("comment_id", [""])[0]
else:
    uid = ""

print(f"UID Page: {uid}")
