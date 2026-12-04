import requests
import html
import re
from datetime import datetime

PROXY_HOST = ""
PROXY_PORT = "8771"
PROXY_USER = ""
PROXY_PASS = ""
PROXY_URL = f"http://{PROXY_USER}:{PROXY_PASS}@{PROXY_HOST}:{PROXY_PORT}"
PROXIES = {"http": PROXY_URL, "https": PROXY_URL}

url = ""
comment_id = ""

session = requests.Session()
session.trust_env = False

headers = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

print("Fetching URL...")
response = session.get(url, headers=headers, timeout=30, proxies=PROXIES)
text = html.unescape(response.text)

print(f"Response length: {len(text)}")
print(f"Comment ID found {text.count(comment_id)} times")

# Search for content patterns near comment_id
patterns_to_test = [
    (r'"body"\s*:\s*\{\s*"text"\s*:\s*"([^"\\]*(?:\\.[^"\\]*)*)"', "body.text"),
    (r'"message"\s*:\s*\{\s*"text"\s*:\s*"([^"\\]*(?:\\.[^"\\]*)*)"', "message.text"),
    (r'"translatable_body"\s*:\s*\{\s*"text"\s*:\s*"([^"\\]*(?:\\.[^"\\]*)*)"', "translatable_body.text"),
    (r'"preferred_body"\s*:\s*\{\s*"text"\s*:\s*"([^"\\]*(?:\\.[^"\\]*)*)"', "preferred_body.text"),
    (r'"comment_text"\s*:\s*"([^"\\]*(?:\\.[^"\\]*)*)"', "comment_text"),
]

# Find area around comment_id
idx = text.find(comment_id)
if idx > 0:
    # Get 5000 chars before and after
    start = max(0, idx - 5000)
    end = min(len(text), idx + 5000)
    near_text = text[start:end]

    print(f"\n=== Searching patterns near comment_id ===")
    for pattern, name in patterns_to_test:
        matches = re.findall(pattern, near_text)
        if matches:
            print(f"\n{name}: {len(matches)} matches")
            for m in matches[:3]:
                cleaned = m.replace("\\n", " ").replace("\\t", " ")[:200]
                print(f"  - {cleaned}")

    # Also search for "text" fields
    text_matches = re.findall(r'"text"\s*:\s*"([^"\\]{10,200}(?:\\.[^"\\]*)*)"', near_text)
    print(f"\n=== Generic 'text' fields (10+ chars): {len(text_matches)} matches ===")
    for m in text_matches[:10]:
        cleaned = m.replace("\\n", " ").replace("\\t", " ")[:150]
        print(f"  - {cleaned}")

# Save a portion for manual inspection
with open("debug_response.txt", "w", encoding="utf-8") as f:
    if idx > 0:
        start = max(0, idx - 3000)
        end = min(len(text), idx + 3000)
        f.write(text[start:end])
        print(f"\nSaved {end-start} chars around comment_id to debug_response.txt")
