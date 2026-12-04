import requests

ACCESS_TOKEN = ""

url = "https://graph.facebook.com/v19.0/me/accounts"

params = {
    "access_token": ACCESS_TOKEN,
    "fields": "id,name,access_token,category,tasks"
}

response = requests.get(url, params=params, timeout=30)

data = response.json()

if "data" in data:
    print("=== DANH SÁCH PAGE ===")
    for page in data["data"]:
        print("ID:", page["id"])
        print("Name:", page["name"])
        print("Category:", page.get("category"))
        print("Tasks:", page.get("tasks"))
        print("Page Token:", page.get("access_token"))
        print("-" * 50)
else:
    print("Lỗi:", data)