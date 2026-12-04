import requests
import json

# Headers chung
common_headers = {
    "accept": "application/json, text/plain, */*",
    "authorization": "",
    "referer": "https://traffic90.com/",
    "sec-ch-ua": "\"Not:A-Brand\";v=\"99\", \"Google Chrome\";v=\"145\", \"Chromium\";v=\"145\"",
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": "\"Windows\"",
    "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/145.0.0.0 Safari/537.36"
}

# API 1: paid - Số tiền khả dụng
url_paid = "https://api.traffic90.com/api/v1/payment-mission-spam/paid"
headers_paid = common_headers.copy()
headers_paid["api_key"] = ""

response_paid = requests.get(url_paid, headers=headers_paid)
data_paid = response_paid.json()
kha_dung = data_paid['data']['totalAmountCanWithdraw'] if data_paid.get('data') else 0

# API 2: pending - Số tiền chờ rút
url_pending = "https://api.traffic90.com/api/v1/payment-mission-spam/pending"
headers_pending = common_headers.copy()
headers_pending["api_key"] = ""

response_pending = requests.get(url_pending, headers=headers_pending)
data_pending = response_pending.json()
cho_rut = data_pending.get('data', 0)

print(f"Khả dụng: {kha_dung}")
print(f"Chờ rút: {cho_rut}")
