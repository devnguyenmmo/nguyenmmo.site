import requests
import json
import re


COOKIE = ""

user_id = re.search(r'c_user=(\d+);', COOKIE).group(1)

url = "https://www.facebook.com/groups/create/"

new_headers = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36 Edg/143.0.0.0',
    'Content-Type': 'application/x-www-form-urlencoded',
    'sec-ch-ua-full-version-list': '"Microsoft Edge";v="143.0.3650.75", "Chromium";v="143.0.7499.41", "Not A(Brand";v="24.0.0.0"',
    'sec-ch-ua-platform': '"Windows"',
    'sec-ch-ua': '"Microsoft Edge";v="143", "Chromium";v="143", "Not A(Brand";v="24"',
    'x-fb-friendly-name': 'useGroupsCometCreateMutation',
    'sec-ch-ua-mobile': '?0',
    'sec-ch-ua-model': '""',
    'x-asbd-id': '359341',
    'x-fb-lsd': 'XrudeeZ1XcexijALDIK3UA',
    'sec-ch-prefers-color-scheme': 'dark',
    'sec-ch-ua-platform-version': '"15.0.0"',
    'origin': 'https://www.facebook.com',
    'sec-fetch-site': 'same-origin',
    'sec-fetch-mode': 'cors',
    'sec-fetch-dest': 'empty',
    'referer': 'https://www.facebook.com/groups/create/',
    'accept-language': 'vi,en;q=0.9',
    'priority': 'u=1, i',
    'Cookie': COOKIE
}

try:
    response = requests.get(url, headers=new_headers).text
    fb_dtsg_match = re.search(
        r'"DTSGInitialData",\[\],\{"token":"(.*?)"\}', response)
    lsd_match = re.search(r'"LSD",\[\],\{"token":"(.*?)"\}', response)
    jazoest_match = re.search(r"jazoest=(\d+)", response)
    
    if fb_dtsg_match and lsd_match and jazoest_match:
        fb_dtsg = fb_dtsg_match.group(1)
        lsd = lsd_match.group(1)
        jazoest = jazoest_match.group(1)
        
        print(f"fb_dtsg: {fb_dtsg}")
        print(f"jazoest: {jazoest}")
        print(f"lsd: {lsd}")
    else:
        print("Không tìm thấy token!")

except Exception as e:
    print(f"Lỗi: {str(e)}")
