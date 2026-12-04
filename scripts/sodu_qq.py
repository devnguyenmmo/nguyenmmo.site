import requests

BASE_URL = "https://api-qq88.traffic90.com"
API_KEYS = {
    "paid": "",
    "pendingPayment": ""
}

headers = {
    "accept": "application/json, text/plain, */*",
    "accept-encoding": "gzip, deflate, br, zstd",
    "accept-language": "vi,vi-VN;q=0.9,fr-FR;q=0.8,fr;q=0.7,en-US;q=0.6,en;q=0.5",
    "authorization": "",
    "cookie": "",
    "origin": "https://qq88.traffic90.com",
    "referer": "https://qq88.traffic90.com/",
    "sec-ch-ua": '"Not:A-Brand";v="99", "Google Chrome";v="145", "Chromium";v="145"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-site",
    "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/145.0.0.0 Safari/537.36"
}

# Paid - Khả dụng
headers["api_key"] = API_KEYS["paid"]
response = requests.get(f"{BASE_URL}/api/v1/payment-mission-spam/paid", headers=headers)
data = response.json()["data"]
kha_dung = data["totalAmountCanWithdraw"]

# PendingPayment - Chờ rút
headers["api_key"] = API_KEYS["pendingPayment"]
response2 = requests.get(f"{BASE_URL}/api/v1/payment-mission-spam/pendingPayment", headers=headers)
cho_rut = response2.json()["data"]

print(f"Khả dụng: {kha_dung:,}")
print(f"Chờ rút: {cho_rut:,}")
