# accept_fixed.py
# -*- coding: utf-8 -*-
"""
Script gộp: Mời quản trị viên + Accept lời mời
Hỗ trợ cả chế độ CLI và GUI (CustomTkinter)
Flow: 
  1. Nhập danh sách tài khoản mời (uid|pass|cookie)
  2. Nhập danh sách cookie tài khoản cần mời
  3. Mời liên tục tất cả tài khoản
  4. Accept tất cả tài khoản
"""

import os
import re
import json
import time
import sys
import argparse
import threading
import uuid

import requests
import os as _os_root, sys as _sys_root
_PROJECT_ROOT = _os_root.path.abspath(_os_root.path.join(_os_root.path.dirname(__file__), "..", ".."))
if _PROJECT_ROOT not in _sys_root.path:
    _sys_root.path.insert(0, _PROJECT_ROOT)
from core import pyotp, unlock, login

# Thử import customtkinter, nếu không có thì dùng CLI
try:
    import customtkinter as ctk
    from tkinter import messagebox
    HAS_GUI = True
except ImportError:
    HAS_GUI = False

# ================== HÀM HỖ TRỢ ==================
def log(msg: str):
    print(f"[LOG] {msg}")

def get_user_id_from_cookie(cookie: str) -> str:
    m = re.search(r"c_user=(\d+);", cookie)
    if not m:
        raise ValueError("Không tìm thấy c_user")
    return m.group(1)

def get_xs_parts(cookie: str):
    m = re.search(r"xs=([^;]+);", cookie)
    if not m:
        return None, None
    parts = m.group(1).split(":")
    if len(parts) >= 4:
        return parts[0], parts[3]
    return None, None

def build_full_fb_dtsg(base_fb_dtsg: str, cookie: str) -> str:
    p0, p3 = get_xs_parts(cookie)
    if p0 and p3:
        return f"{base_fb_dtsg}:{p0}:{p3}"
    return base_fb_dtsg

def add_i_user_to_cookie(cookie: str, i_user: str) -> str:
    if re.search(r'i_user=', cookie):
        cookie = re.sub(r'i_user=[^;]*;?', f'i_user={i_user};', cookie)
    else:
        cookie = f'i_user={i_user};{cookie}'
    return cookie

def parse_account_line(line: str) -> dict:
    """Parse dòng uid|password|cookie/2fa|cookie thành dict
    - 1st: uid
    - 2nd: password  
    - 3rd: nếu có c_user thì là cookie, không thì là 2FA
    - 4th: cookie (nếu có)
    - Xóa || trùng thành |
    """
    line = line.strip()
    if not line or line.startswith('#'):
        return None
    
    # Xử lý xóa || thừa (nhiều || liên tiếp -> 1 |)
    while '||' in line:
        line = line.replace('||', '|')
    
    parts = [p.strip() for p in line.split('|') if p.strip()]
    
    if len(parts) >= 4:
        # uid|password|xxx|cookie
        third = parts[2]
        if 'c_user' in third or 'sb' in third:
            # 3rd là cookie
            return {
                'uid': parts[0],
                'password': parts[1],
                'cookie': third,
                '2fa': '',
                'extra_cookie': parts[3] if len(parts) > 3 else ''
            }
        else:
            # 3rd là 2FA, 4th là cookie
            return {
                'uid': parts[0],
                'password': parts[1],
                'cookie': parts[3] if len(parts) > 3 else '',
                '2fa': third,
                'extra_cookie': ''
            }
    elif len(parts) == 3:
        # uid|password|cookie (hoặc uid|password|2fa nếu không có c_user)
        third = parts[2]
        if 'c_user' in third or 'sb' in third:
            return {
                'uid': parts[0],
                'password': parts[1],
                'cookie': third,
                '2fa': '',
                'extra_cookie': ''
            }
        else:
            return {
                'uid': parts[0],
                'password': parts[1],
                'cookie': '',
                '2fa': third,
                'extra_cookie': ''
            }
    elif len(parts) == 2:
        # uid|cookie (không có password)
        return {
            'uid': parts[0],
            'password': '',
            'cookie': parts[1],
            '2fa': '',
            'extra_cookie': ''
        }
    else:
        # Chỉ có cookie
        return {
            'uid': '',
            'password': '',
            'cookie': line,
            '2fa': '',
            'extra_cookie': ''
        }

# ================== FILE MANAGEMENT ==================
def load_invite_list(file_path: str) -> list:
    """Load danh sách từ file invite.txt"""
    if not os.path.exists(file_path):
        return []
    
    targets = []
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            lines = [line.strip() for line in f if line.strip() and not line.strip().startswith('#')]
        
        for line in lines:
            parsed = parse_account_line(line)
            if parsed:
                targets.append(parsed)
    except Exception as e:
        print(f"Lỗi đọc file {file_path}: {e}")
    
    return targets

def save_to_file(file_path: str, accounts: list, mode: str = 'a'):
    """Lưu danh sách account ra file"""
    try:
        with open(file_path, mode, encoding='utf-8') as f:
            for acc in accounts:
                if mode == 'w':
                    # Write mode - format: cookie only or uid|password|cookie
                    if acc.get('uid') and acc.get('password'):
                        line = f"{acc['uid']}|{acc['password']}|{acc.get('cookie', '')}"
                    elif acc.get('cookie'):
                        line = acc['cookie']
                    else:
                        continue
                else:
                    # Append mode - same format
                    if acc.get('uid') and acc.get('password'):
                        line = f"{acc['uid']}|{acc['password']}|{acc.get('cookie', '')}"
                    elif acc.get('cookie'):
                        line = acc['cookie']
                    else:
                        continue
                f.write(line + '\n')
        return True
    except Exception as e:
        print(f"Lỗi ghi file {file_path}: {e}")
        return False

def remove_line_from_file(file_path: str, index: int):
    """Xóa dòng thứ index khỏi file"""
    if not os.path.exists(file_path):
        return
    
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            lines = f.readlines()
        
        if 0 <= index < len(lines):
            lines.pop(index)
            
            with open(file_path, 'w', encoding='utf-8') as f:
                f.writelines(lines)
    except Exception as e:
        print(f"Lỗi xóa dòng: {e}")
# Danh sách API Keys
PROXY_API_KEYS = [
    "",
    "",
    ""
]

# Proxy regions
PROXY_REGIONS = {
    'bac': 'Miền Bắc',
    'trung': 'Miền Trung',
    'nam': 'Miền Nam',
    'random': 'Ngẫu nhiên'
}

def get_current_proxy(api_key: str, log_widget=None) -> dict:
    """Lấy thông tin proxy hiện tại"""
    if log_widget:
        _log = lambda m: log_to_text(log_widget, m)
    else:
        _log = log
    
    url = "https://api.kiotproxy.com/api/v1/proxies/current"
    params = {"key": api_key}
    
    try:
        response = requests.get(url, params=params, timeout=30)
        data = response.json()
        
        if data.get("success"):
            proxy_info = data.get("data", {})
            _log(f"   ✓ Current Proxy: {proxy_info.get('host')}:{proxy_info.get('httpPort')} ({proxy_info.get('location')})")
            return {
                "http": proxy_info.get("http", ""),
                "socks5": proxy_info.get("socks5", ""),
                "host": proxy_info.get("host", ""),
                "port": proxy_info.get("httpPort", 0),
                "location": proxy_info.get("location", ""),
                "expirationAt": proxy_info.get("expirationAt", 0),
                "ttl": proxy_info.get("ttl", 0),
                "ttc": proxy_info.get("ttc", 0),
                "api_key": api_key
            }
        else:
            _log(f"   ⚠️ Current Proxy Error: {data.get('message', 'Unknown error')}")
            return None
    except Exception as e:
        _log(f"   ❌ Exception: {e}")
        return None

def get_new_proxy(api_key: str, region: str = 'random', log_widget=None) -> dict:
    """Lấy proxy mới"""
    if log_widget:
        _log = lambda m: log_to_text(log_widget, m)
    else:
        _log = log
    
    url = "https://api.kiotproxy.com/api/v1/proxies/new"
    params = {"key": api_key, "region": region}
    
    try:
        response = requests.get(url, params=params, timeout=30)
        data = response.json()
        
        if data.get("success"):
            proxy_info = data.get("data", {})
            _log(f"   ✓ New Proxy: {proxy_info.get('host')}:{proxy_info.get('httpPort')} ({proxy_info.get('location')})")
            return {
                "http": proxy_info.get("http", ""),
                "socks5": proxy_info.get("socks5", ""),
                "host": proxy_info.get("host", ""),
                "port": proxy_info.get("httpPort", 0),
                "location": proxy_info.get("location", ""),
                "expirationAt": proxy_info.get("expirationAt", 0),
                "ttl": proxy_info.get("ttl", 0),
                "ttc": proxy_info.get("ttc", 0),
                "api_key": api_key
            }
        else:
            _log(f"   ⚠️ New Proxy Error: {data.get('message', 'Unknown error')}")
            return None
    except Exception as e:
        _log(f"   ❌ Exception: {e}")
        return None

def get_proxy_with_fallback(proxy_keys: list, region: str = 'random', log_widget=None, use_new: bool = False) -> dict:
    """Lấy proxy với fallback: current -> new -> retry current sau 5s
    Returns: dict chứa thông tin proxy hoặc None nếu không lấy được
    """
    if log_widget:
        _log = lambda m: log_to_text(log_widget, m)
    else:
        _log = log
    
    _log(f"🔄 Đang lấy Proxy (region: {region})...")
    
    for api_key in proxy_keys:
        _log(f"   Thử key: {api_key[:10]}...")
        
        # Luôn lấy current trước
        proxy_info = get_current_proxy(api_key, log_widget)
        if proxy_info:
            return proxy_info
        
        # Current lỗi, thử new
        _log(f"   ⚠️ Current proxy lỗi, thử new...")
        proxy_info = get_new_proxy(api_key, region, log_widget)
        if proxy_info:
            return proxy_info
        
        # New cũng lỗi, sleep 5s rồi thử lại current
        _log(f"   ⚠️ New proxy lỗi, thử lại current sau 5s...")
        time.sleep(5)
        
        proxy_info = get_current_proxy(api_key, log_widget)
        if proxy_info:
            return proxy_info
        
        # Thử key tiếp theo
        _log(f"   ⚠️ Key {api_key[:10]} không lấy được proxy, thử key khác...")
    
    _log("❌ Không lấy được proxy từ bất kỳ key nào!")
    return None

def build_proxy_dict(http_proxy: str) -> dict:
    """Chuyển đổi proxy string thành dict cho requests"""
    if not http_proxy:
        return None
    
    # Format: host:port
    if ':' in http_proxy:
        return {
            "http": f"http://{http_proxy}",
            "https": f"http://{http_proxy}"
        }
    return None

def save_proxy_config(config_path: str, proxy_list: list, region: str, api_keys: list):
    """Lưu cấu hình proxy"""
    config = {
        "proxy_list": proxy_list,
        "region": region,
        "api_keys": api_keys
    }
    try:
        with open(config_path, 'w', encoding='utf-8') as f:
            json.dump(config, f, indent=2, ensure_ascii=False)
        return True
    except Exception as e:
        print(f"Lỗi lưu config: {e}")
        return False

def load_proxy_config(config_path: str) -> dict:
    """Tải cấu hình proxy"""
    if not os.path.exists(config_path):
        return None
    try:
        with open(config_path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception as e:
        print(f"Lỗi đọc config: {e}")
        return None

# ================== BƯỚC 1: LẤY DANH SÁCH PAGE ==================
def get_all_profiles(cookie: str, log_widget=None, max_pages=999, proxies=None):
    """Lấy danh sách tất cả page/profile (có pagination)"""
    if log_widget:
        _log = lambda m: log_to_text(log_widget, m)
    else:
        _log = log
    
    _log("🔄 Lấy danh sách page...")
    
    url = "https://www.facebook.com/api/graphql/"
    user_id = get_user_id_from_cookie(cookie)
    
    session = requests.Session()
    session.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36 Edg/143.0.0.0",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "vi,en;q=0.9",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "same-origin",
        "Sec-Fetch-User": "?1",
        "Upgrade-Insecure-Requests": "1",
        "Cookie": cookie
    })
    
    # Sử dụng proxy nếu có
    if proxies:
        session.proxies.update(proxies)
    
    resp1 = session.get("https://www.facebook.com/groups/create/", timeout=30, allow_redirects=True)
    content = resp1.text
    
    if content.find('id="login_form"') > 0:
        _log("❌ Cookie hết hạn!")
        return []
    
    fb_dtsg_match = re.search(r'"DTSGInitialData",\[\],\{"token":"(.*?)"\}', content)
    lsd_match = re.search(r'"LSD",\[\],\{"token":"(.*?)"\}', content)
    jazoest_match = re.search(r'name="jazoest" value="(\d+)"', content) or re.search(r"jazoest=(\d+)", content)
    
    if not fb_dtsg_match or not lsd_match or not jazoest_match:
        _log("❌ Không lấy được tokens")
        return []
    
    fb_dtsg = fb_dtsg_match.group(1)
    lsd = lsd_match.group(1)
    jazoest = jazoest_match.group(1)
    fb_dtsg_full = build_full_fb_dtsg(fb_dtsg, cookie)
    
    all_profiles = []
    cursor = None
    page = 0
    
    while page < max_pages:
        page += 1
        
        variables = {
            "count": 20,
            "cursor": cursor,
            "filter_ids": None,
            "scale": 1,
            "search": None
        }
        
        payload = {
            "av": user_id,
            "__aaid": "0",
            "__user": user_id,
            "__a": "1",
            "__req": "2z",
            "__hs": "20505.HCSV2:comet_pkg.2.1...0",
            "dpr": "1",
            "__ccg": "EXCELLENT",
            "__rev": "1033810692",
            "__s": "w3bl76:wwonf7:dqj1vf",
            "__hsi": "7609128735678312462",
            "__comet_req": "15",
            "fb_dtsg": fb_dtsg_full,
            "jazoest": jazoest,
            "lsd": lsd,
            "__spin_r": "1033810692",
            "__spin_b": "trunk",
            "__spin_t": "1771638341",
            "fb_api_caller_class": "RelayModern",
            "fb_api_req_friendly_name": "CometProfileSwitcherDialogListPaginationQuery",
            "server_timestamps": "true",
            "variables": json.dumps(variables, separators=(",", ":")),
            "doc_id": "24673778975623080",
        }
        
        headers = {
            "authority": "www.facebook.com",
            "accept": "*/*",
            "content-type": "application/x-www-form-urlencoded",
            "origin": "https://www.facebook.com",
            "referer": f"https://www.facebook.com/profile.php?id={user_id}",
            "x-fb-lsd": lsd,
            "Cookie": cookie,
        }
        
        resp2 = session.post(url, headers=headers, data=payload, timeout=30)
        text = resp2.text
        
        if text.startswith("for (;;);"):
            text = text[9:]
        
        try:
            data = json.loads(text)
            profiles = data.get("data", {}).get("viewer", {}).get("actor", {}).get("profiles", {}).get("edges", [])
            
            if not profiles:
                break
            
            for edge in profiles:
                profile = edge.get("node", {}).get("profile", {})
                profile_id = profile.get("id")
                profile_name = profile.get("name", "Unknown")
                delegate_page_id = profile.get("delegate_page_id")
                
                all_profiles.append({
                    "id": profile_id,
                    "name": profile_name,
                    "delegate_page_id": delegate_page_id
                })
                
                # Log từng page
                _log(f"   📄 Page {len(all_profiles)}: {profile_id} | {profile_name}")
            
            page_info = data.get("data", {}).get("viewer", {}).get("actor", {}).get("profiles", {}).get("page_info", {})
            has_next = page_info.get("has_next_page", False)
            cursor = page_info.get("end_cursor", None)
            
            if not has_next or not cursor:
                break
                
        except Exception as e:
            _log(f"❌ Lỗi: {e}")
            break
    
    _log(f"✓ Tổng {len(all_profiles)} pages/profiles")
    return all_profiles

# ================== BƯỚC 2: MỜI ADMIN ==================
def invite_admin(cookie_with_iuser, i_user, target_uid, inviter_password, log_widget=None, proxies=None):
    """Mời người dùng làm admin
    Returns:
        - True: Mời thành công
        - False: Mời thất bại
        - "already_admin": Đã là admin
        - "has_invite": Đã có lời mời
    """
    if log_widget:
        _log = lambda m: log_to_text(log_widget, m)
    else:
        _log = log
    
    session = requests.Session()
    session.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36 Edg/143.0.0.0",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "vi,en;q=0.9",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "same-origin",
        "Sec-Fetch-User": "?1",
        "Upgrade-Insecure-Requests": "1",
        "Cookie": cookie_with_iuser
    })
    
    # Sử dụng proxy nếu có
    if proxies:
        session.proxies.update(proxies)
    
    # Lấy tokens
    resp1 = session.get("https://www.facebook.com/groups/create/", timeout=30, allow_redirects=True)
    content = resp1.text
    
    fb_dtsg_match = re.search(r'"DTSGInitialData",\[\],\{"token":"(.*?)"\}', content)
    lsd_match = re.search(r'"LSD",\[\],\{"token":"(.*?)"\}', content)
    jazoest_match = re.search(r'name="jazoest" value="(\d+)"', content) or re.search(r"jazoest=(\d+)", content)
    
    if not fb_dtsg_match or not lsd_match or not jazoest_match:
        _log("❌ Không lấy được tokens")
        return False
    
    fb_dtsg = build_full_fb_dtsg(fb_dtsg_match.group(1), cookie_with_iuser)
    lsd = lsd_match.group(1)
    jazoest = jazoest_match.group(1)

    # Tìm user
    url2 = "https://www.facebook.com/api/graphql/"
    headers2 = {
        "Content-Type": "application/x-www-form-urlencoded",
        "x-fb-friendly-name": "useProfilePlusAddPermissionsSearchDataSourceQuery",
        "x-fb-lsd": lsd,
        "origin": "https://www.facebook.com",
        "sec-fetch-site": "same-origin",
        "sec-fetch-mode": "cors",
        "sec-fetch-dest": "empty",
        "referer": "https://www.facebook.com/settings/?tab=profile_access",
    }
    
    data2 = {
        "av": i_user,
        "__aaid": "0",
        "__user": i_user,
        "__a": "1",
        "__req": "1a",
        "__hs": "20240.HYP:comet_plat_default_pkg.2.1...0",
        "dpr": "1",
        "__ccg": "GOOD",
        "__rev": "1023384863",
        "__dyn": "7xeUmK1ixt0mUK2Wmh0noeEb8nwgUao5-ewSwMwNw9G2S0Lo6u3y4o1DU2_CxS320qa0FE886C11wBz81s8hwGxu782lwv89kbxS1FwnE6a0D85m1mzXw8W58jwGzEaE2iwJK14xm1Wxfxm16wUws9o8oaU3VwWwLyESE2KwkQq0xoc86-bwHwNxe6Uak0zU8oC1Iwqo4e4UcEeE4WVU-4FqwIxW1fBG2-2K0UE620hG",
        "__comet_req": "1",
        "fb_dtsg": fb_dtsg,
        "jazoest": jazoest,
        "lsd": lsd,
        "__spin_r": "1023384863",
        "__spin_b": "trunk",
        "__spin_t": "1748798223",
        "fb_api_caller_class": "RelayModern",
        "fb_api_req_friendly_name": "useProfilePlusAddPermissionsSearchDataSourceQuery",
        "variables": json.dumps({"search_term": target_uid}),
        "server_timestamps": "true",
        "doc_id": "9673725249401044"
    }
    
    response2 = session.post(url2, headers=headers2, data=data2, timeout=30)
    
    # Check: Nếu không tìm thấy user trong search, có thể đã là admin hoặc đã mời
    if '"profile_plus_user_search":[]' in response2.text:
        _log("   ⚠️ Không tìm thấy trong search, kiểm tra lại...")
        
        # Cách 1: Vào page settings để kiểm tra
        # Dùng i_user (page ID) để check
        check_urls = [
            f"https://www.facebook.com/profile.php?id={i_user}",
            f"https://www.facebook.com/{i_user}/settings/admin/",
            f"https://www.facebook.com/pages/manage/settings/admin/?cid={i_user}"
        ]
        
        for check_url in check_urls:
            try:
                check_resp = session.get(check_url, timeout=30)
                if check_resp.status_code == 200:
                    check_content = check_resp.text
                    # Kiểm tra các dấu hiệu đã là admin
                    if (('"role":"ADMIN"' in check_content or '"role":"OWNER"' in check_content) and target_uid in check_content):
                        _log("   ⏭️ Đã là ADMIN rồi!")
                        return "already_admin"
                    # Kiểm tra đã mời chưa
                    if 'profile_admin_invite_id' in check_content or 'pending_invite' in check_content:
                        _log("   ⏭️ Đã có lời mời trước đó!")
                        return "has_invite"
            except:
                pass
        
        # Cách 2: Thử gọi API để xem user đã có trong page chưa
        # Query để lấy thông tin admin của page
        try:
            # Lấy fb_dtsg từ response trước đó
            fb_dtsg_match2 = re.search(r'"DTSGInitialData",\[\],\{"token":"(.*?)"\}', response2.text)
            lsd_match2 = re.search(r'"LSD",\[\],\{"token":"(.*?)"\}', response2.text)
            
            if fb_dtsg_match2 and lsd_match2:
                # Thử query PageAdminRoles
                check_payload = data2.copy()
                check_payload["fb_api_req_friendly_name"] = "PageAdminRolesQuery"
                check_payload["variables"] = json.dumps({"pageID": i_user})
                check_payload["doc_id"] = "6176302885773792"
                
                check_resp2 = session.post(url2, headers=headers2, data=check_payload, timeout=30)
                check_text2 = check_resp2.text
                
                if check_text2.startswith("for (;;);"):
                    check_text2 = check_text2[9:]
                
                # Kiểm tra user có trong danh sách admin không
                if target_uid in check_text2:
                    if '"role":"ADMIN"' in check_text2 or '"role":"OWNER"' in check_text2:
                        _log("   ⏭️ Đã là ADMIN (qua API)!")
                        return "already_admin"
                    
                # Kiểm tra invite đã gửi chưa
                if '"invite_status"' in check_text2 or '"has_pending_invite"' in check_text2:
                    _log("   ⏭️ Đã có lời mời!")
                    return "has_invite"
        except Exception as e:
            _log(f"   ⚠️ Lỗi check API: {e}")
        
        # Nếu không xác định được nhưng search không thấy, có thể đã là admin
        # Trả về "not_sure" để GUI xử lý
        _log("   ⚠️ Không xác định được - thử mời...")
        # Tiếp tục thử mời

    # Xác thực mật khẩu (nếu có)
    if inviter_password:
        headers3 = headers2.copy()
        headers3["x-fb-friendly-name"] = "ProfilePlusMarkReauthedMutation"
        
        data3 = data2.copy()
        data3["fb_api_req_friendly_name"] = "ProfilePlusMarkReauthedMutation"
        data3["variables"] = json.dumps({
            "input": {
                "password": {"sensitive_string_value": inviter_password},
                "actor_id": i_user,
                "client_mutation_id": "1"
            }
        })
        data3["doc_id"] = "24066063156313418"
        
        response3 = session.post(url2, headers=headers3, data=data3, timeout=30)
        
        if '"reauth_is_successful":true' not in response3.text:
            _log("❌ Xác thực mật khẩu thất bại")
            return False

    # Gửi lời mời
    headers4 = headers2.copy()
    headers4["x-fb-friendly-name"] = "ProfilePlusCoreAppAdminInviteMutation"
    
    data4 = data2.copy()
    data4["fb_api_req_friendly_name"] = "ProfilePlusCoreAppAdminInviteMutation"
    data4["variables"] = json.dumps({
        "input": {
            "additional_profile_id": i_user,
            "admin_id": target_uid,
            "admin_visibility": "Unspecified",
            "grant_full_control": True,
            "actor_id": i_user,
            "client_mutation_id": "2"
        },
        "scale": "1"
    })
    data4["doc_id"] = "9662579520458217"
    
    response4 = session.post(url2, headers=headers4, data=data4, timeout=30)
    
    # Check các trường hợp đặc biệt
    response_text = response4.text
    
    if '"is_invite_sent":true' in response_text:
        return True
    
    # Đã có lời mời rồi - kiểm tra nhiều pattern hơn
    if any(x in response_text for x in ['"already_invited"', 'INVITE_ALREADY_SENT', 'already_sent', 'INVITE_EXISTS', 'duplicate', 'already added', 'is_self']):
        _log("   ⏭️ Đã có lời mời trước đó!")
        return "has_invite"
    
    # Đã là admin - kiểm tra nhiều pattern hơn
    if any(x in response_text for x in ['"user_is_admin"', 'ALREADY_ADMIN', 'already_admin', 'IS_ADMIN', 'is_an_admin', 'PERMISSION_DENIED', 'permission_denied', 'can_not', 'cannot', 'error']):
        _log("   ⏭️ Đã là admin!")
        return "already_admin"
    
    _log(f"❌ Lỗi mời: {response_text[:100]}")
    return False

# ================== CHECK: ĐÃ LÀ ADMIN CHƯA ==================
def check_is_already_admin(user_cookie, page_id, log_widget=None, proxies=None):
    """Kiểm tra xem user đã là admin của page chưa bằng cách so sánh danh sách page"""
    if log_widget:
        _log = lambda m: log_to_text(log_widget, m)
    else:
        _log = log
    
    _log(f"🔍 Kiểm tra xem đã là admin chưa...")
    
    try:
        # Cách chính xác: Lấy danh sách page của user và kiểm tra
        target_profiles = get_all_profiles(user_cookie, log_widget, max_pages=50, proxies=proxies)
        
        if not target_profiles:
            _log("   ⚠️ Không lấy được danh sách page")
            return False, "error"
        
        # Kiểm tra xem page_id có trong danh sách không
        for p in target_profiles:
            if str(p['id']) == str(page_id):
                _log(f"   ✓ Đã là admin! (Page '{p['name']}' có trong danh sách)")
                return True, "already_admin"
        
        _log("   ✗ Chưa là admin (page không có trong danh sách)")
        return False, "not_admin"
        
    except Exception as e:
        _log(f"   ❌ Lỗi kiểm tra: {e}")
        return False, "error"

# ================== BƯỚC 3: ACCEPT ADMIN ==================
def initialize_session(cookie, proxies=None):
    url = "https://www.facebook.com/"
    headers = {
        "Cookie": cookie,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Sec-Fetch-User": "?1",
        "Upgrade-Insecure-Requests": "1",
    }

    try:
        resp = requests.get(url, headers=headers, timeout=30, proxies=proxies)
        resp.raise_for_status()
        text = resp.text

        session_params = {"fb_dtsg": "", "jazoest": "", "lsd": ""}

        fb_dtsg_match = re.search(r'"DTSGInitialData",\[\],\{"token":"(.*?)"\}', text)
        if fb_dtsg_match:
            session_params["fb_dtsg"] = fb_dtsg_match.group(1)
        else:
            fb_dtsg_match = re.search(r'name="fb_dtsg" value="([^"]+)"', text)
            if fb_dtsg_match:
                session_params["fb_dtsg"] = fb_dtsg_match.group(1)

        lsd_match = re.search(r'"LSD",\[\],\{"token":"(.*?)"\}', text)
        if lsd_match:
            session_params["lsd"] = lsd_match.group(1)
        else:
            lsd_match = re.search(r'"LSD",\[\],{"token":"([^"]+)"}', text)
            if lsd_match:
                session_params["lsd"] = lsd_match.group(1)

        jazoest_match = re.search(r"name=\"jazoest\" value=\"(\d+)\"", text)
        if not jazoest_match:
            jazoest_match = re.search(r"jazoest=(\d+)", text)
        if jazoest_match:
            session_params["jazoest"] = jazoest_match.group(1)

        if not session_params["jazoest"] and session_params["fb_dtsg"]:
            total = sum(ord(c) for c in session_params["fb_dtsg"])
            session_params["jazoest"] = str(total)

        if not all([session_params["fb_dtsg"], session_params["jazoest"], session_params["lsd"]]):
            raise ValueError("Không thể lấy đủ fb_dtsg, jazoest và lsd")

        return session_params
    except Exception as e:
        raise Exception(f"Lỗi khi lấy session params: {e}")

def get_profile_admin_invite_id_from_profile(cookie, profile_id, proxies=None):
    url = f"https://www.facebook.com/profile.php?id={profile_id}"

    headers = {
        "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
        "accept-language": "en-US,en;q=0.9",
        "cookie": cookie,
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36",
        "sec-ch-ua": '"Google Chrome";v="143", "Chromium";v="143", "Not A(Brand";v="24"',
        "sec-ch-ua-full-version-list": '"Google Chrome";v="143.0.7499.170", "Chromium";v="143.0.7499.170", "Not A(Brand";v="24.0.0.0"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
        "sec-fetch-dest": "document",
        "sec-fetch-mode": "navigate",
        "sec-fetch-site": "none",
        "sec-fetch-user": "?1",
        "upgrade-insecure-requests": "1",
    }

    try:
        resp = requests.get(url, headers=headers, timeout=30, proxies=proxies, allow_redirects=True)
        resp.raise_for_status()
        if resp.encoding is None:
            resp.encoding = "utf-8"
        text = resp.text

        patterns = [
            r'"profile_admin_invite_id"\s*:\s*"(\d+)"',
            r'profile_admin_invite_id["\']?\s*:\s*["\']?(\d+)',
            r'"profileAdminInviteId"\s*:\s*"(\d+)"',
        ]

        for pat in patterns:
            m = re.search(pat, text)
            if m:
                return m.group(1)

        return None
    except Exception as e:
        return None

def accept_admin(receiver_cookie, page_id, proxies=None, log_widget=None):
    if log_widget:
        _log = lambda m: log_to_text(log_widget, m)
    else:
        _log = log
    
    invite_id = get_profile_admin_invite_id_from_profile(receiver_cookie, page_id, proxies)
    
    if not invite_id:
        _log("⚠️ Không tìm thấy invite_id")
        return False, "Không tìm thấy invite_id"

    cookies_dict = {}
    for item in receiver_cookie.split(";"):
        item = item.strip()
        if "=" in item:
            k, v = item.split("=", 1)
            cookies_dict[k] = v
    
    user_id = cookies_dict.get('c_user', '')
    
    session = requests.Session()
    if proxies:
        session.proxies.update(proxies)
    session.cookies.update(cookies_dict)
    
    try:
        session_params = initialize_session(receiver_cookie, proxies)
    except Exception as e:
        _log(f"❌ Lỗi: {e}")
        return False, str(e)

    url = "https://www.facebook.com/api/graphql/"
    current_time = str(int(time.time()))

    headers = {
        'authority': 'www.facebook.com',
        'accept': '*/*',
        'accept-language': 'en-US,en;q=0.9',
        'content-type': 'application/x-www-form-urlencoded',
        'origin': 'https://www.facebook.com',
        'priority': 'u=1, i',
        'referer': f'https://www.facebook.com/profile.php?id={page_id}',
        'sec-ch-ua': '"Google Chrome";v="143", "Chromium";v="143", "Not A(Brand";v="24"',
        'sec-ch-ua-full-version-list': '"Google Chrome";v="143.0.7499.170", "Chromium";v="143.0.7499.170", "Not A(Brand";v="24.0.0.0"',
        'sec-ch-ua-mobile': '?0',
        'sec-ch-ua-platform': '"Windows"',
        'sec-fetch-dest': 'empty',
        'sec-fetch-mode': 'cors',
        'sec-fetch-site': 'same-origin',
        'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36',
        'x-asbd-id': '359341',
        'x-fb-friendly-name': 'ProfilePlusCometAcceptOrDeclineAdminInviteMutation',
        'x-fb-lsd': session_params['lsd'],
    }

    form_data = {
        '__aaid': '0',
        '__user': user_id,
        '__a': '1',
        '__req': '1',
        '__hs': '20455.HCSV2:comet_pkg.2.1...0',
        'dpr': '1',
        '__ccg': 'EXCELLENT',
        '__rev': '1031565780',
        '__s': '5q45eo:wknzxq:fy6i62',
        '__hsi': '7590681035166966744',
        '__comet_req': '1',
        'fb_dtsg': session_params['fb_dtsg'],
        'jazoest': session_params['jazoest'],
        'lsd': session_params['lsd'],
        '__spin_r': '1031565780',
        '__spin_b': 'trunk',
        '__spin_t': current_time,
        '__crn': 'comet.fbweb.CometProfileTimelineListViewRoute',
        'fb_api_caller_class': 'RelayModern',
        'fb_api_req_friendly_name': 'ProfilePlusCometAcceptOrDeclineAdminInviteMutation',
        'server_timestamps': 'true',
        'variables': json.dumps({
            "input": {
                "client_mutation_id": current_time,
                "actor_id": user_id,
                "is_accept": True,
                "profile_admin_invite_id": invite_id,
                "user_id": page_id
            },
            "scale": 1
        }),
        'doc_id': '33774348612164545',
    }

    try:
        resp = session.post(url, headers=headers, data=form_data, timeout=30)
        
        text = resp.text
        if text.startswith("for (;;);"):
            text = text[9:]

        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return False, "JSON parse error"

        if "error" in data:
            err = data.get("errorDescription", "Unknown error")
            return False, f"Lỗi {err}"

        return True, "Đã accept"
    except Exception as e:
        return False, str(e)


# ================== HÀM HỖ TRỢ CHO GUI ==================
def log_to_text(widget, msg: str):
    timestamp = time.strftime("%H:%M:%S")
    widget.insert("end", f"[{timestamp}] {msg}\n")
    widget.see("end")


# ================== ALLOW FUNCTION (từ unlock.py) ==================
import httpx
import uuid

class REQUESTS_FACEBOOK:
    def __init__(self, Cookie, proxies=None):
        self.proxies = proxies
        self.api = httpx.Client(http2=True, timeout=60, follow_redirects=True)
        self.api.headers.update({
            'accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7',
            'accept-language': 'en-GB,en-US;q=0.9,en;q=0.8,vi;q=0.7',
            'dpr': '0.8',
            'priority': 'u=0, i',
            'sec-ch-prefers-color-scheme': 'light',
            'sec-ch-ua': '"Not(A:Brand";v="8", "Chromium";v="144", "Google Chrome";v="144"',
            'sec-ch-ua-full-version-list': '"Not(A:Brand";v="8.0.0.0", "Chromium";v="144.0.7559.133", "Google Chrome";v="144.0.7559.133"',
            'sec-ch-ua-mobile': '?0',
            "sec-ch-ua-model": "",
            "sec-ch-ua-platform": '"Windows"',
            "sec-ch-ua-platform-version": '"10.0.0"',
            "sec-fetch-dest": "document",
            "sec-fetch-mode": "navigate",
            "sec-fetch-site": "same-origin",
            "sec-fetch-user": "?1",
            "upgrade-insecure-requests": "1",
            "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/145.0.0.0 Safari/537.36"
        })
        Cookie_dict = {
            item.strip().split('=', 1)[0]:
            item.strip().split('=', 1)[1]
            for item in Cookie.split(';')
            if '=' in item
        }

        self.uid = Cookie_dict.get('c_user')
        self.api.cookies.update(Cookie_dict)
        
        # Áp dụng proxy nếu có
        if proxies:
            self.api.proxies = proxies

        self.check_account()

    def check_account(self):
        url = self.api.get(url=f'https://www.facebook.com/', timeout=30).url
        html = self.api.get(url=url, timeout=30).text

        self.fb_dtsg = html.split(r'''["DTSGInitialData",[],{"token":"''')[1].split(r'''"},''')[0]
        self.jazoest = html.split(r'''&jazoest=''')[1].split(r'''",''')[0]
        self.LSD = html.split(r'''["LSD",[],{"token":"''')[1].split(r'''"},''')[0]

    def allow(self):
        UUID = str(uuid.uuid4())

        data = {
            "av": self.uid,
            "__aaid": "0",
            "__user": self.uid,
            "__a": "1",
            "__req": "1m",
            "__hs": "20502.HYP:comet_pkg.2.1...0",
            "dpr": "1",
            "__ccg": "EXCELLENT",
            "__rev": "1033603337",
            "__s": "e4p203:c2vys8:alig9h",
            "__hsi": "7608072444447393724",
            '__dyn': '7xeUjGU5a5Q1ryaxG4Vp41twWwIxu13wFwhUngS3q2ibwNw9G2Saw8i2S1DwUx60GE5O0BU2_CxS320qa321Rwwwqo462mcwfG12wOx62G5Usw9m1YwBgK7o6C1uwoE4G17yovwRwlE-U2exi4UaEW2G1jwUBwJK14xm3y3aexfxmu3W3rwxwjFovUaU3VwLyEbUGdG1QwVwwwOg2cwMwhEkxebwHwKG4UrwFg2fwxyo566k1fxC13xecwBwWzUlwEKufxamEbbxG1fBG2-2K2G1Rwgo620XEaUcEK6Eqwby',
            '__csr': 'gaI2l95hT97mzMXf6HOiNPbfdOltlsmx5HraxcbRcy8GnKYtsAXWuVfXndTHnmzszitHRgyJGiiQWFLQlljBGlaTLVLLh9AFu_nuiSiQFfQhr-l9fABVJ29rm8FXu5FoG-jGWDGihCBzKD8LCXy9oGrmbDy6KnCBG8zVECdD-FpExe26aDxl5z-aKbGbhQp1qui8LUixiiq4UbokGu7Gh8C2648mGcByGyo-44VEux2fxKmUnGi5ei48bbykm2mq7GVEizoHCigiyofUK4bx-mmayqAxaE5y8z8G8wNyUbWzEaFEa8iCyU9UO7EnAyU9EC2N90gU4G4U6m8AwyUiABxe6WwJxu4o6rxSF8y2u2m17U5e3K0YU6-0oG1bwKx24aU1RpE9km1rwTw4Jw4twn877wfO0PoeE1HUeU723qdGq322y09yx20gi1wwhojw0Idw1QiE5y1Zw5dg37wNg0Pu2mt06tG05a_Ufk00VntwedwfC07oodE6C8w16S04rUmwdu1QwaG0Am11DojwmPe10w0HCwoU0PC0ju0b8c0cdwno0bg-9Q05pE0sCw8C0UO3U6UMuw3Fo2Lw12G0CU0PS8U1aU1-42y4E12k0cMw',
            "fb_dtsg": self.fb_dtsg,
            "jazoest": self.jazoest,
            "lsd": self.LSD,
            '__hsdp': 'gk81bA8iNii8wCz5ax4iy48z9A4E5128shE4Ghb7mkx0WyAowG4GxsG48OaJ8Aj68mxknb3Qrgl2cQ8TfNFSx224fjN4f8mAX8xXkGcx4j7hcJkWcbDPIhrQOBKysydq4hW_QHcGpqhkna9ClCPEeEQrqix2hpAVi7G8kF3AWa8N0AI4i1oYyi6ZqIaNk8K6FjaIX4Bh1GiRbBlRiGSRG-ABKtp9ahCAmbcQRr4246-iiaG46y6mq5P2-hy9kFCNgjnayAlCCBApa5d0MUVcMvQ4UGPxm5EHzSEoojjCyeAm3254UJIEbkazEFayx50iobWiBxWfDFih8ytrxm58rxkK48S4ugi886EV0QBGhmC5-ax21cBAgkwBKt38ScGfzE4WbiicpxiVcEpUOAi9z8jyF4Q7odUCq10xm2m7EKfwh8K3GF5zU9EG6oWq2C2N9Q6k2e5e2G7A2S2C0CEmw8tzE2W-u8g4O4tm0gGq1aJsw-14m0Ok7EgU2dwhe6UpwOBwNGaacxe0QQawDwzwDRAy87O0Ko8o6i1BxC1by8lw6Fwn825xK8wVw4bwxw8W2S0gem1zwa6q0Lo1tU6a0IE1kUS0pS3W0RU1poO09bw68wh81h80xi3C0zU1r81DE2iwIwa20D8W1Hw4_w4XG08-wRwbm1Xw5vwYw6Nwn89o3FwgU0Re3q48vwj80ya0G81c87m1-waG',
            '__hblp': '1C14x2dy984S1qwFo8o10Elyob8nwk43S0REmyWwCxt0k8565ojAwKw4mxycwyxy4Epwfmag7Obz8G58ixq5GxGim4oy2qq68b8bo5W1_wgUny84HwqQ78y0x84y1Hwe-FoaEvwTw9mbxWbwae4E9EG6oWq2C2OUvwzzFo4K2W7oK0CEmwOig521Aw5SxOu1gBg42dw4Fx-4F83Hwj8dUUwO4-0QoK2u0zU3-Cw46wl83dw6cwhVEky9EbE6abxK0x8co7W2S0gem783Hwc68weq1rwg84i8wba2S0x86q2Gezo4C4E7K0N8fE3nwd-1cCBUW6EO1JwUyo2twba0ta14w9G0Go0xi2i58e85q0mO2-i1fw4pwkoy2m4ob82bxi0D8W3m4Vk6E3Kwk81eWw2d8B1S5E2RyEqwAwMwc61xwXwYw6ex648C1iwBwDwhU7C13wfm09rwUx27U4O0hC0gy2e1Bwmovg2FwGAwCwg4u1ExmcBG8wDwoU6K36m0op0',
            '__sjsp': 'gk81bA8iNii8wCz5ax4iy48z9A4E5128shE4Ghb7mkx1YqyAowG4GzitEgz8GQyhf58mxi5iMxkl6Q5gzd2dPYqtEgwx3RT4gYxeAX8TQydiEO4hctsIylez2UAKPtLjl5KyvidqkIuHZaOKCmAl5XypGVIEytx5xau49u7Ux1R28bUZyU9kEgxi2y16x28y9k8K2qaz9Voj88zA8g4J288j1iegb5OAhlooyGah08S0AUy1hwl82-wooaE2Kw5bwau',
            "__spin_r": "1033603337",
            "__spin_b": "trunk",
            '__comet_req': '15',
            "__spin_t": "1771392404",
            "fb_api_caller_class": "RelayModern",
            "fb_api_req_friendly_name": "useSaharaCometConsentPostPromptOutcomeServerMutation",
            'variables': r'''{"input":{"client_mutation_id":"2","actor_id":"%s","device_id":null,"experience_id":"%s","extra_params_json":"{\"__aectx__\":\"{\\\"id\\\":\\\"%s\\\",\\\"flows\\\":[{\\\"id\\\":\\\"user_cookie_choice_v2\\\",\\\"prompts\\\":[{\\\"id\\\":\\\"user_cookie_choice_granular_control\\\"}]}]}\"}","flow":"USER_COOKIE_CHOICE_V2","inputs_json":"{\"other_company_trackers_on_foa\":\"\",\"advertising\":\"\",\"analytics\":\"\",\"content_and_media\":\"\",\"productivity\":\"\",\"fb_trackers_on_other_companies\":\"\",\"ADOBE_MARKETO\":\"\",\"GOOGLE_ADS\":\"\",\"KOCHAVA\":\"\",\"LINKEDIN_MARKETING\":\"\",\"SALESFORCE_MARKETING\",\"X_ADS\":\"\",\"GOOGLE_ANALYTICS\":\"\",\"MEDALLIA\":\"\",\"AMAZON_AWS_CONTENT\":\"\",\"BRIGHTEDGE\":\"\",\"CLOUDFRONT\":\"\",\"GIPHY\":\"\",\"GOOGLE_MEDIA\":\"\",\"NEW_YORK_TIMES\":\"\",\"SOUNDCLOUD\":\"\",\"SPOTIFY\":\"\",\"SPREAKER\":\"\",\"TED\",\"TENOR\":\"\",\"TIKTOK\":\"\",\"VIMEO\":\"\",\"X\":\"\",\"YOUTUBE\":\"\",\"APPLE_PAY\":\"\",\"CHILI_PIPER\":\"\",\"GOOGLE\":\"\",\"JIO\":\"\",\"MAPBOX\":\"\",\"card_index_0_learnt_more\":\"\",\"card_index_1_learnt_more\":\"\",\"card_index_2_learnt_more\":\"\",\"card_index_3_learnt_more\":\"\"}","outcome":"APPROVED","outcome_data_json":"{}","prompt":"USER_COOKIE_CHOICE_GRANULAR_CONTROL","runtime":"SAHARA","source":"pft_user_cookie_choice","surface":"FACEBOOK_COMET"}}''' % (
            self.uid, UUID, UUID),
            "server_timestamps": "true",
            "doc_id": "9822638027828705"
        }

        a = self.api.post(url='https://www.facebook.com/api/graphql/', headers={
            'content-type': 'application/x-www-form-urlencoded',
            "origin": "https://www.facebook.com",
            "referer": "https://www.facebook.com/",
            'accept': '*/*',
        }, data=data)
        return a.text


def unlock_account(target: dict, log_widget=None, proxies=None) -> dict:
    """Chạy allow() + unlock checkpoint cho tài khoản trước khi accept"""
    if log_widget:
        _log = lambda m: log_to_text(log_widget, m)
    else:
        _log = log
    
    cookie = target.get('cookie', '')
    uid = target.get('uid', '')
    password = target.get('password', '')
    twofa = target.get('2fa', '')
    
    if not cookie:
        return {'cookie': '', 'status': 'error', 'message': 'Không có cookie'}
    
    _log("🔓 Đang chạy unlock...")
    
    # Session dùng chung
    session = requests.Session()
    if proxies:
        session.proxies.update(proxies)
    
    headers = {
        'User-Agent': 'Mozilla/5.0 (Linux; Android 15; RMX5020 Build/AP3A.240617.008) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/139.0.7258.143 Mobile Safari/537.36',
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7',
        'Content-Type': 'application/x-www-form-urlencoded',
        'origin': 'https://m.facebook.com',
        'x-requested-with': 'mark.via.gp',
        'sec-fetch-site': 'same-origin',
        'sec-fetch-mode': 'navigate',
        'sec-fetch-user': '?1',
        'sec-fetch-dest': 'document',
    }
    
    try:
        # Bước 1: Thử unlock checkpoint trước
        dt = session.get('https://www.facebook.com/', headers=headers, cookies={'cookie': cookie}, timeout=30).text
        
        if 'checkpoint/1501092823525282' in dt:
            _log("   ⚠️ Bị checkpoint - đang unlock...")
            try:
                fb_dtsg = dt.split('name="fb_dtsg" value="')[1].split('"')[0]
                jazoest = dt.split('name="jazoest" value="')[1].split('"')[0]
            except:
                pass
            else:
                data = {'jazoest': jazoest, 'fb_dtsg': fb_dtsg}
                time.sleep(5)
                session.post('https://m.facebook.com/checkpoint/601051028565049/submit/',
                            cookies={'cookie': cookie}, headers=headers, data=data, timeout=30)
        
        # Bước 2: Nếu có uid/password thì login lại
        if uid and password:
            _log("   🔄 Đang login lại...")
            login_result = fb_login(uid, password, twofa, session)
            if login_result:
                new_cookie = login_result.get('cookie', '')
                if new_cookie:
                    cookie = new_cookie
                    _log("   ✓ Login thành công")
        
        # Bước 3: Chạy allow()
        _log("   🔄 Đang chạy allow()...")
        proxy_dict = None
        if proxies:
            http_proxy = proxies.get('http', '')
            if http_proxy:
                proxy_dict = {'http://': http_proxy, 'https://': http_proxy}
        
        fb = REQUESTS_FACEBOOK(cookie, proxies=proxy_dict)
        fb.allow()
        
        _log("   ✓ Unlock/Allow hoàn tất")
        return {'cookie': cookie, 'status': 'success', 'message': 'OK'}
        
    except Exception as e:
        _log(f"   ⚠️ Lỗi: {e}")
        # Vẫn trả về success để tiếp tục accept
        return {'cookie': cookie, 'status': 'success', 'message': 'OK'}


def fb_login(uid, password, twofa, session):
    """Login Facebook bằng uid/password/2fa"""
    url = "https://b-graph.facebook.com/auth/login"
    headers = {
        "content-type": "application/x-www-form-urlencoded",
        "x-fb-request-analytics-tags": '{"network_tags":{"product":"350685531728","retry_attempt":"0"},"application_tags":"unknown"}',
        "x-fb-net-hni": "45201",
        "zero-rated": "0",
        "x-fb-sim-hni": "45201",
        "x-fb-connection-quality": "EXCELLENT",
        "x-fb-friendly-name": "authenticate",
        "user-agent": "Dalvik/2.1.0 (Linux; U; Android 9; 23113RKC6C Build/PQ3A.190705.08211809) [FBAN/FB4A;FBAV/417.0.0.33.65;FBPN/com.facebook.katana;FBLC/vi_VN;FBBV/480086274;FBCR/MobiFone;FBMF/Redmi;FBBD/Redmi;FBDV/23113RKC6C;FBSV/9;FBCA/x86:armeabi-v7a;FBDM/{density=1.5,width=1280,height=720};FB_FW/1;FBRV/0;]",
        "authorization": "OAuth null",
        "x-fb-connection-type": "WIFI",
        "x-fb-device-group": "3342",
        "priority": "u=3,i",
        "x-fb-http-engine": "Liger",
        "x-fb-client-ip": "True",
        "x-fb-server-cluster": "True"
    }
    data = {
        "adid": "a63f3e1b-4446-40dd-be8f-9a01e5207062",
        "format": "json",
        "device_id": "",
        "email": uid,
        "password": password,
        "generate_analytics_claim": "1",
        "community_id": "",
        "linked_guest_account_userid": "",
        "cpl": "true",
        "try_num": "1",
        "family_device_id": "",
        "secure_family_device_id": "",
        "sim_serials": '["89014103211118510720"]',
        "credentials_type": "password",
        "openid_flow": "android_login",
        "openid_provider": "google",
        "openid_tokens": "[]",
        "account_switcher_uids": '["' + uid + '"]',
        "generate_session_cookies": "1",
        "error_detail_type": "button_with_disabled",
        "source": "login",
        "machine_id": "",
        "jazoest": "22610",
        "locale": "vi_VN",
        "client_country_code": "VN",
        "fb_api_req_friendly_name": "authenticate",
        "fb_api_caller_class": "Fb4aAuthHandler",
        "api_key": "",
        "sig": "214049b9f17c38bd767de53752b53946",
        "access_token": ""
    }
    
    try:
        response = session.post(url, headers=headers, data=data)
        response_json = response.json()
        
        # Nếu cần 2FA
        if 'error' in response_json and 'error_data' in response_json.get('error', {}):
            if not twofa:
                return None
            
            twofactor_code = pyotp.TOTP(twofa).now()
            
            response_2 = session.post('https://b-graph.facebook.com/auth/login', data={
                'locale': 'vi_VN',
                'format': 'json',
                'email': uid,
                'device_id': str(uuid.uuid4()),
                'access_token': "",
                'generate_session_cookies': 'true',
                'generate_machine_id': '1',
                'twofactor_code': twofactor_code,
                'credentials_type': 'two_factor',
                'error_detail_type': 'button_with_disabled',
                'first_factor': response_json['error']['error_data']['login_first_factor'],
                'password': password,
                'userid': response_json['error']['error_data']['uid'],
                'machine_id': response_json['error']['error_data']['login_first_factor']
            }, headers=headers)
            
            try:
                response_2_json = response_2.json()
                if 'session_cookies' in response_2_json:
                    cookies_string = ""
                    for cookie in response_2_json['session_cookies']:
                        cookies_string += f"{cookie['name']}={cookie['value']}; "
                    return {'cookie': cookies_string.rstrip('; '), 'access_token': response_2_json.get('access_token', '')}
            except:
                return None
        
        # Không cần 2FA
        if 'session_cookies' in response_json:
            cookies_string = ""
            for cookie in response_json['session_cookies']:
                cookies_string += f"{cookie['name']}={cookie['value']}; "
            return {'cookie': cookies_string.rstrip('; '), 'access_token': response_json.get('access_token', '')}
        
        return None
        
    except:
        return None


# ================== GUI CLASS ==================
if HAS_GUI:
    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("blue")
    
    class FacebookAdminApp(ctk.CTk):
        def __init__(self):
            super().__init__()
            
            self.title("Facebook Admin Tool - Mời Nhiều + Accept")
            self.geometry("1200x1100")
            self.resizable(True, True)
            
            self.create_widgets()
            
        def create_widgets(self):
            # Biến lưu trữ proxy - MẶC ĐỊNH BẬT PROXY
            self.proxy_config = {
                "enabled": True,
                "proxy_list": [],  # Danh sách proxy tĩnh
                "api_keys": PROXY_API_KEYS,
                "region": "random",
                "current_proxy": None,
                "use_api": True  # True dùng API, False dùng proxy tĩnh
            }
            
            # Header
            self.header_frame = ctk.CTkFrame(self, fg_color="transparent")
            self.header_frame.grid(row=0, column=0, padx=20, pady=(20, 10), sticky="ew")
            
            self.title_label = ctk.CTkLabel(
                self.header_frame,
                text="🔧 Facebook Admin Tool - Mời Nhiều + Accept + Proxy",
                font=ctk.CTkFont(size=22, weight="bold")
            )
            self.title_label.pack(side="left")
            
            # === PROXY FRAME ===
            self.proxy_frame = ctk.CTkFrame(self)
            self.proxy_frame.grid(row=1, column=0, padx=20, pady=10, sticky="ew")
            
            ctk.CTkLabel(self.proxy_frame, text="🌐 CẤU HÌNH PROXY:", 
                        font=ctk.CTkFont(size=14, weight="bold")).pack(anchor="w", padx=10, pady=(10, 5))
            
            # Proxy enable checkbox - MẶC ĐỊNH BẬT
            self.proxy_enabled = ctk.CTkCheckBox(
                self.proxy_frame,
                text="Bật sử dụng Proxy",
                font=ctk.CTkFont(size=12),
                command=self.toggle_proxy_config
            )
            self.proxy_enabled.pack(anchor="w", padx=10, pady=5)
            self.proxy_enabled.select()  # Mặc định bật
            
            # API Keys input
            api_frame = ctk.CTkFrame(self.proxy_frame, fg_color="transparent")
            api_frame.pack(fill="x", padx=10, pady=5)
            
            ctk.CTkLabel(api_frame, text="API Keys (mỗi dòng 1 key):", font=ctk.CTkFont(size=11)).pack(anchor="w")
            self.api_keys_text = ctk.CTkTextbox(api_frame, height=60, font=("Consolas", 10))
            self.api_keys_text.pack(fill="x", pady=5)
            # Mặc định thêm 3 API keys
            default_keys = ""
            self.api_keys_text.insert("1.0", default_keys)
            
            # Current proxy label
            self.current_proxy_label = ctk.CTkLabel(
                self.proxy_frame,
                text="❌ Chưa có Proxy",
                text_color="#666",
                font=ctk.CTkFont(size=11)
            )
            self.current_proxy_label.pack(anchor="w", padx=10, pady=5)
            
            # Mặc định bật proxy nên các controls được enable sẵn
            
            # Tài khoản mời
            self.inviter_frame = ctk.CTkFrame(self)
            self.inviter_frame.grid(row=2, column=0, padx=20, pady=10, sticky="ew")
            
            ctk.CTkLabel(self.inviter_frame, text="📤 TÀI KHOẢN MỜI (uid|password|cookie):", 
                        font=ctk.CTkFont(size=14, weight="bold")).pack(anchor="w", padx=10, pady=(10, 5))
            
            self.inviter_text = ctk.CTkTextbox(self.inviter_frame, height=40, font=("Consolas", 11))
            self.inviter_text.pack(fill="x", padx=10, pady=5)
            
            # Nút Load Pages
            self.load_btn = ctk.CTkButton(
                self.inviter_frame,
                text="📥 Load Pages",
                command=self.load_pages,
                fg_color="#2B579A",
                height=35
            )
            self.load_btn.pack(fill="x", padx=10, pady=5)
            
            ctk.CTkLabel(self.inviter_frame, text="📋 Chọn Page để mời:", font=ctk.CTkFont(weight="bold")).pack(anchor="w", padx=10, pady=(10, 5))
            
            # Search entry + ComboBox
            self.page_search = ctk.CTkEntry(
                self.inviter_frame,
                placeholder_text="🔍 Tìm kiếm theo tên hoặc nhập ID page...",
                height=35
            )
            self.page_search.pack(fill="x", padx=10, pady=(5, 5))
            self.page_search.bind("<KeyRelease>", self.on_page_search)
            
            self.page_combo = ctk.CTkComboBox(
                self.inviter_frame,
                values=["--- Nhập tài khoản mời rồi bấm Load ---"],
                state="readonly",
                width=400
            )
            self.page_combo.pack(fill="x", padx=10, pady=5)
            
            # Label hiển thị page đang chọn
            self.page_label = ctk.CTkLabel(
                self.inviter_frame, 
                text="", 
                text_color="#666",
                font=ctk.CTkFont(size=11)
            )
            self.page_label.pack(anchor="w", padx=10, pady=(0, 5))
            
            # === DANH SÁCH TỪ FILE INVITE.TXT ===
            self.target_file_frame = ctk.CTkFrame(self)
            self.target_file_frame.grid(row=3, column=0, padx=20, pady=10, sticky="ew")
            
            ctk.CTkLabel(self.target_file_frame, text="📥 DANH SÁCH MỜI TỪ FILE (invite.txt):", 
                        font=ctk.CTkFont(size=14, weight="bold")).pack(anchor="w", padx=10, pady=(10, 5))
            
            # Label hiển thị số lượng trong file
            self.invite_count_label = ctk.CTkLabel(
                self.target_file_frame,
                text="📊 Số lượng: 0 | Đã xử lý: 0 | Thành công: 0 | Thất bại: 0",
                font=ctk.CTkFont(size=12, weight="bold"),
                text_color="#17A2B8"
            )
            self.invite_count_label.pack(anchor="w", padx=10, pady=5)
            
            # Các nút xem file
            self.file_btn_frame = ctk.CTkFrame(self.target_file_frame, fg_color="transparent")
            self.file_btn_frame.pack(fill="x", padx=10, pady=5)
            
            self.view_invite_btn = ctk.CTkButton(
                self.file_btn_frame,
                text="📂 Xem invite.txt",
                command=self.view_invite_file,
                fg_color="#6C757D",
                height=30,
                width=120
            )
            self.view_invite_btn.pack(side="left", padx=5)
            
            self.view_ok_btn = ctk.CTkButton(
                self.file_btn_frame,
                text="✅ Xem ok.txt",
                command=self.view_ok_file,
                fg_color="#28A745",
                height=30,
                width=120
            )
            self.view_ok_btn.pack(side="left", padx=5)
            
            self.view_failed_btn = ctk.CTkButton(
                self.file_btn_frame,
                text="❌ Xem failed.txt",
                command=self.view_failed_file,
                fg_color="#DC3545",
                height=30,
                width=120
            )
            self.view_failed_btn.pack(side="left", padx=5)
            
            self.refresh_file_btn = ctk.CTkButton(
                self.file_btn_frame,
                text="🔄 Làm mới",
                command=self.refresh_invite_count,
                fg_color="#17A2B8",
                height=30,
                width=100
            )
            self.refresh_file_btn.pack(side="left", padx=5)
            
            # Nút actions
            self.action_frame = ctk.CTkFrame(self, fg_color="transparent")
            self.action_frame.grid(row=4, column=0, padx=20, pady=10)
            
            self.start_btn = ctk.CTkButton(
                self.action_frame,
                text="🚀 BẮT ĐẦU (Mời 1 + Accept)",
                command=self.start_process,
                fg_color="#28A745",
                height=40,
                width=250,
                font=ctk.CTkFont(size=14, weight="bold")
            )
            self.start_btn.pack(side="left", padx=5)
            
            self.clear_btn = ctk.CTkButton(
                self.action_frame,
                text="🗑️ Clear Logs",
                command=self.clear_log,
                fg_color="#DC3545",
                height=40,
                width=100
            )
            self.clear_btn.pack(side="left", padx=5)
            
            # Log
            self.log_frame = ctk.CTkFrame(self)
            self.log_frame.grid(row=5, column=0, padx=20, pady=(0, 20), sticky="nsew")
            self.grid_rowconfigure(5, weight=1)
            self.grid_columnconfigure(0, weight=1)
            
            ctk.CTkLabel(self.log_frame, text="📝 LOG:", font=ctk.CTkFont(weight="bold")).pack(anchor="w", padx=10, pady=(10, 5))
            
            # Thêm scrollbar cho log
            log_scroll = ctk.CTkScrollbar(self.log_frame)
            log_scroll.pack(side="right", fill="y", padx=(0, 10), pady=5)
            
            self.log_text = ctk.CTkTextbox(self.log_frame, wrap="word", font=("Consolas", 11), 
                                           yscrollcommand=log_scroll.set)
            self.log_text.pack(fill="both", expand=True, padx=(10, 0), pady=5)
            log_scroll.configure(command=self.log_text.yview)
            
            # Biến lưu trữ
            self.profiles = []
            self.invite_results = []  # Lưu kết quả mời: (page_id, target_cookie)
            
            # Biến đếm
            self.total_processed = 0
            self.success_count = 0
            self.failed_count = 0
            
            # File paths
            self.invite_file = "invite.txt"
            self.ok_file = "ok.txt"
            self.failed_file = "failed.txt"
            
            # Khởi tạo trạng thái proxy mặc định
            self.toggle_proxy_config()
            
            # Cập nhật số lượng
            self.refresh_invite_count()
            
        def parse_inviter_info(self):
            """Parse thông tin tài khoản mời (không login)"""
            lines = self.inviter_text.get("1.0", "end").strip().split('\n')
            for line in lines:
                line = line.strip()
                if line and not line.startswith('#'):
                    acc = parse_account_line(line)
                    if acc:
                        uid = acc.get('uid', '')
                        password = acc.get('password', '')
                        if uid and password:
                            return acc
            return None
        
        def get_inviter_info(self):
            """Lấy thông tin tài khoản mời - LUÔN LUÔN login để lấy cookie mới"""
            # Parse trước
            acc = self.parse_inviter_info()
            if not acc:
                return None
            
            uid = acc.get('uid', '')
            password = acc.get('password', '')
            old_cookie = acc.get('cookie', '')
            
            log_to_text(self.log_text, "🔐 Đang login để lấy cookie mới...")
            
            # Lấy proxy đang sử dụng
            proxies = self.get_current_proxy_dict()
            
            # Build session string: uid|password|cookie (để lấy datr)
            session_str = f"{uid}|{password}"
            if old_cookie:
                session_str += f"|{old_cookie}"
            elif acc.get('2fa'):
                session_str += f"|{acc['2fa']}"
            
            try:
                result = login.login_with_session(
                    session_str=session_str,
                    proxy_dict=proxies,
                    convert_all_tokens=True,
                    region="random"
                )
                
                if result and result.get('success'):
                    # Parse kết quả login để lấy cookie mới
                    new_cookie = result.get('cookies', {}).get('string', '')
                    if new_cookie:
                        new_acc = {
                            'uid': uid,
                            'password': password,
                            'cookie': new_cookie,
                            '2fa': acc.get('2fa', '')
                        }
                        log_to_text(self.log_text, f"   ✓ Login thành công! Cookie mới: {new_cookie[:30]}...")
                        return new_acc
                    else:
                        log_to_text(self.log_text, "   ❌ Login thất bại: Không lấy được cookie")
                else:
                    error_msg = result.get('error', 'Unknown error') if result else 'Unknown error'
                    log_to_text(self.log_text, f"   ❌ Login thất bại: {error_msg}")
            except Exception as e:
                log_to_text(self.log_text, f"   ❌ Lỗi login: {e}")
            return None
        
        def load_pages(self):
            """Load pages từ tài khoản mời"""
            inviter = self.parse_inviter_info()
            if not inviter:
                messagebox.showwarning("Cảnh báo", "Vui lòng nhập tài khoản mời (uid|password|cookie)!")
                return
            
            self.load_btn.configure(state="disabled", text="⏳ Đang load...")
            
            # 🔄 LUÔN LUÔN lấy proxy MỚI
            log_to_text(self.log_text, "\n🔄 Đang lấy proxy MỚI...")
            new_proxy = self.get_proxy()
            if not new_proxy:
                messagebox.showerror("Lỗi Proxy", "Không lấy được proxy! Vui lòng thử lại.")
                self.load_btn.configure(state="normal", text="📥 Load Pages")
                return
            log_to_text(self.log_text, f"   ✓ Proxy mới: {new_proxy.get('host')}:{new_proxy.get('port')}")
            
            # Truyền inviter chưa login để thread tự login
            thread = threading.Thread(target=self._load_pages_thread, args=(inviter,))
            thread.daemon = True
            thread.start()
            
        def _load_pages_thread(self, inviter):
            try:
                # Log thông tin inviter đã parse
                log_to_text(self.log_text, f"📋 Thông tin tài khoản:")
                log_to_text(self.log_text, f"   uid: {inviter.get('uid', 'N/A')}")
                log_to_text(self.log_text, f"   pass: {inviter.get('password', 'N/A')}")
                log_to_text(self.log_text, f"   2fa: {inviter.get('2fa', 'N/A')}")
                log_to_text(self.log_text, f"   cookie: {inviter.get('cookie', 'N/A')[:50]}...")
                
                # LUÔN LUÔN login để lấy cookie mới (chạy trong thread)
                uid = inviter.get('uid', '')
                password = inviter.get('password', '')
                old_cookie = inviter.get('cookie', '')
                
                log_to_text(self.log_text, "🔐 Đang login để lấy cookie mới...")
                
                proxies = self.get_current_proxy_dict()
                
                # Build session string
                session_str = f"{uid}|{password}"
                if old_cookie:
                    session_str += f"|{old_cookie}"
                elif inviter.get('2fa'):
                    session_str += f"|{inviter['2fa']}"
                
                result = login.login_with_session(
                    session_str=session_str,
                    proxy_dict=proxies,
                    convert_all_tokens=True,
                    region="random"
                )
                
                if result and result.get('success'):
                    new_cookie = result.get('cookies', {}).get('string', '')
                    if new_cookie:
                        inviter['cookie'] = new_cookie
                        log_to_text(self.log_text, f"   ✓ Login thành công! Cookie mới: {new_cookie[:30]}...")
                    else:
                        log_to_text(self.log_text, "   ❌ Login thất bại: Không lấy được cookie")
                        return
                else:
                    error_msg = result.get('error', 'Unknown error') if result else 'Unknown error'
                    log_to_text(self.log_text, f"   ❌ Login thất bại: {error_msg}")
                    return
                
                # Sau khi login xong mới load pages
                self.profiles = get_all_profiles(inviter['cookie'], self.log_text, proxies=proxies)
                
                if self.profiles:
                    self.after(0, self._update_page_list)
                else:
                    self.after(0, lambda: messagebox.showerror("Lỗi", "Không lấy được danh sách page!"))
            except Exception as e:
                error_msg = str(e)
                self.after(0, lambda msg=error_msg: messagebox.showerror("Lỗi", msg))
            finally:
                self.after(0, lambda: self.load_btn.configure(state="normal", text="📥 Load Pages"))
        
        def _update_page_list(self):
            values = []
            for p in self.profiles:
                delegate = p.get('delegate_page_id', '')
                delegate_str = f"|{delegate}" if delegate else ""
                values.append(f"{p['id']}{delegate_str}|{p['name']}")
            
            if not values:
                values = ["Không có page nào"]
            
            self.page_combo.configure(values=values)
            self.page_search.delete(0, "end")
            
        def on_page_search(self, event=None):
            """Tìm kiếm page khi gõ - theo ID, delegate, hoặc tên"""
            search_text = self.page_search.get().strip().lower()
            
            if not self.profiles:
                return
            
            # Nếu nhập số thì coi là ID hoặc delegate
            if search_text.isdigit():
                # Tìm theo ID trước
                for p in self.profiles:
                    if str(p['id']) == search_text:
                        delegate = p.get('delegate_page_id', '')
                        delegate_str = f"|{delegate}" if delegate else ""
                        self.page_combo.set(f"{p['id']}{delegate_str}|{p['name']}")
                        self.page_label.configure(text=f"✓ Đã chọn: {p['id']}|{delegate if delegate else ''}|{p['name']}")
                        return
                
                # Tìm theo delegate_page_id
                for p in self.profiles:
                    delegate = p.get('delegate_page_id', '')
                    if delegate and str(delegate) == search_text:
                        delegate_str = f"|{delegate}" if delegate else ""
                        self.page_combo.set(f"{p['id']}{delegate_str}|{p['name']}")
                        self.page_label.configure(text=f"✓ Đã chọn (theo delegate): {p['id']}|{delegate}|{p['name']}")
                        return
                
                # Không tìm thấy
                self.page_label.configure(text=f"❌ Không tìm thấy page ID hoặc delegate: {search_text}")
                return
            
            # Tìm theo tên
            filtered = []
            for p in self.profiles:
                if search_text in p['name'].lower():
                    filtered.append(p)
            
            if filtered:
                values = []
                for p in filtered:
                    delegate = p.get('delegate_page_id', '')
                    delegate_str = f"|{delegate}" if delegate else ""
                    values.append(f"{p['id']}{delegate_str}|{p['name']}")
                self.page_combo.configure(values=values)
                self.page_combo.set(values[0])
                self.page_label.configure(text=f"✓ Tìm thấy {len(filtered)} page")
            else:
                self.page_label.configure(text=f"❌ Không tìm thấy: {search_text}")
        
        def get_selected_page(self):
            """Lấy page được chọn - hỗ trợ cả ID và tên"""
            # Kiểm tra xem có đang nhập ID trong search box không
            search_text = self.page_search.get().strip()
            
            # Nếu nhập số trong search box thì coi là ID trực tiếp
            if search_text.isdigit():
                # Kiểm tra xem có trong danh sách profiles không
                for p in self.profiles:
                    if str(p['id']) == search_text:
                        return str(p['id']), p['name']
                # Nếu không có trong danh sách nhưng là ID hợp lệ
                return search_text, f"Page {search_text}"
            
            # Lấy từ combobox - format: id|delegate_page_id|name
            selected = self.page_combo.get()
            if not selected or "Không có page" in selected or "Nhập tài khoản" in selected:
                return None
            
            # Parse: id|delegate_page_id|name
            parts = selected.split('|', 2)
            if len(parts) >= 3:
                page_id = parts[0]
                name = parts[2]
                return page_id, name
            elif len(parts) == 2:
                # id|name (không có delegate)
                page_id = parts[0]
                name = parts[1]
                return page_id, name
            
            return None
        
        def get_target_list(self):
            """Lấy danh sách tài khoản cần mời từ file invite.txt"""
            return load_invite_list(self.invite_file)
        
        def get_one_target(self):
            """Lấy 1 tài khoản đầu tiên từ file invite.txt và xóa khỏi file"""
            targets = load_invite_list(self.invite_file)
            if not targets:
                return None
            
            # Lấy account đầu tiên
            target = targets[0]
            
            # Xóa dòng đầu tiên khỏi file
            remove_line_from_file(self.invite_file, 0)
            
            return target
        
        def refresh_invite_count(self):
            """Cập nhật số lượng trong các file"""
            # Đếm từng file
            invite_count = len(load_invite_list(self.invite_file))
            ok_count = len(load_invite_list(self.ok_file))
            failed_count = len(load_invite_list(self.failed_file))
            
            total = invite_count + ok_count + failed_count
            processed = ok_count + failed_count
            
            self.invite_count_label.configure(
                text=f"📊 Tổng: {total} | Chờ: {invite_count} | OK: {ok_count} | Failed: {failed_count}"
            )
        
        def view_invite_file(self):
            """Xem nội dung file invite.txt"""
            targets = load_invite_list(self.invite_file)
            if not targets:
                messagebox.showinfo("Thông báo", "File invite.txt trống!")
                return
            
            content = ""
            for i, t in enumerate(targets[:20], 1):  # Chỉ hiển thị 20 dòng đầu
                uid = t.get('uid', 'N/A')
                cookie = t.get('cookie', '')[:30] + '...' if t.get('cookie') else 'N/A'
                content += f"{i}. UID: {uid} | Cookie: {cookie}\n"
            
            if len(targets) > 20:
                content += f"\n... và {len(targets) - 20} dòng khác"
            
            messagebox.showinfo(f"invite.txt ({len(targets)} accounts)", content)
        
        def view_ok_file(self):
            """Xem nội dung file ok.txt"""
            targets = load_invite_list(self.ok_file)
            if not targets:
                messagebox.showinfo("Thông báo", "File ok.txt trống!")
                return
            
            content = ""
            for i, t in enumerate(targets[:20], 1):
                uid = t.get('uid', 'N/A')
                cookie = t.get('cookie', '')[:30] + '...' if t.get('cookie') else 'N/A'
                content += f"{i}. UID: {uid} | Cookie: {cookie}\n"
            
            if len(targets) > 20:
                content += f"\n... và {len(targets) - 20} dòng khác"
            
            messagebox.showinfo(f"ok.txt ({len(targets)} accounts)", content)
        
        def view_failed_file(self):
            """Xem nội dung file failed.txt"""
            targets = load_invite_list(self.failed_file)
            if not targets:
                messagebox.showinfo("Thông báo", "File failed.txt trống!")
                return
            
            content = ""
            for i, t in enumerate(targets[:20], 1):
                uid = t.get('uid', 'N/A')
                cookie = t.get('cookie', '')[:30] + '...' if t.get('cookie') else 'N/A'
                content += f"{i}. UID: {uid} | Cookie: {cookie}\n"
            
            if len(targets) > 20:
                content += f"\n... và {len(targets) - 20} dòng khác"
            
            messagebox.showinfo(f"failed.txt ({len(targets)} accounts)", content)
        
        def start_process(self):
            """Chạy toàn bộ: Mời 1 account → Accept"""
            inviter = self.parse_inviter_info()
            if not inviter:
                messagebox.showwarning("Cảnh báo", "Vui lòng nhập tài khoản mời!")
                return
            
            page_info = self.get_selected_page()
            if not page_info:
                messagebox.showwarning("Cảnh báo", "Vui lòng chọn page!")
                return
            
            # Lấy 1 target từ file và xóa khỏi file
            target = self.get_one_target()
            if not target:
                messagebox.showwarning("Cảnh báo", "File invite.txt đã trống!")
                return
            
            page_id, page_name = page_info
            
            # Disable buttons
            self._set_buttons_disabled(True)
            
            # 🔄 LUÔN LUÔN lấy proxy MỚI mỗi khi bấm nút
            log_to_text(self.log_text, "\n🔄 Đang lấy proxy MỚI...")
            new_proxy = self.get_proxy()
            if not new_proxy:
                messagebox.showerror("Lỗi Proxy", "Không lấy được proxy! Vui lòng thử lại.")
                self._set_buttons_normal()
                return
            log_to_text(self.log_text, f"   ✓ Proxy mới: {new_proxy.get('host')}:{new_proxy.get('port')}")
            
            log_to_text(self.log_text, "\n" + "="*60)
            log_to_text(self.log_text, f"🚀 BẮT ĐẦU QUY TRÌNH")
            log_to_text(self.log_text, f"   Page: {page_name} (ID: {page_id})")
            log_to_text(self.log_text, f"   Account đang xử lý: {target.get('uid', 'N/A')}")
            log_to_text(self.log_text, "="*60)
            
            # Truyền inviter chưa login để thread tự login
            thread = threading.Thread(target=self._run_single_thread, 
                                      args=(inviter, page_id, page_name, target))
            thread.daemon = True
            thread.start()
        
        def _run_single_thread(self, inviter, page_id, page_name, target):
            """Xử lý 1 account: Mời → Accept"""
            # Số lần retry khi proxy lỗi
            max_retries = 2
            
            try:
                # LUÔN LUÔN login trong thread trước
                uid = inviter.get('uid', '')
                password = inviter.get('password', '')
                old_cookie = inviter.get('cookie', '')
                
                log_to_text(self.log_text, "🔐 Đang login tài khoản mời...")
                
                proxies = self.get_current_proxy_dict()
                
                # Thử login, nếu proxy lỗi thì lấy proxy mới và thử lại
                max_retries = 2
                login_success = False
                
                for retry in range(max_retries):
                    try:
                        session_str = f"{uid}|{password}"
                        if old_cookie:
                            session_str += f"|{old_cookie}"
                        elif inviter.get('2fa'):
                            session_str += f"|{inviter['2fa']}"
                        
                        result = login.login_with_session(
                            session_str=session_str,
                            proxy_dict=proxies,
                            convert_all_tokens=True,
                            region="random"
                        )
                        
                        if result and result.get('success'):
                            new_cookie = result.get('cookies', {}).get('string', '')
                            if new_cookie:
                                inviter['cookie'] = new_cookie
                                log_to_text(self.log_text, f"   ✓ Login thành công!")
                                login_success = True
                                break
                            else:
                                log_to_text(self.log_text, "   ❌ Login thất bại: Không lấy được cookie")
                        else:
                            error_msg = result.get('error', 'Unknown error') if result else 'Unknown error'
                            # Kiểm tra nếu là lỗi proxy
                            if 'proxy' in str(error_msg).lower() or 'timed out' in str(error_msg).lower():
                                log_to_text(self.log_text, f"   ⚠️ Proxy lỗi, đang lấy proxy mới...")
                                new_proxy = self.get_proxy()
                                if new_proxy:
                                    proxies = self.get_current_proxy_dict()
                                    log_to_text(self.log_text, f"   ✓ Proxy mới: {new_proxy.get('host')}:{new_proxy.get('port')}")
                                    continue
                            log_to_text(self.log_text, f"   ❌ Login thất bại: {error_msg}")
                            self._handle_failed(target, f"Login inviter: {error_msg}")
                            self._set_buttons_normal()
                            return
                    except Exception as e:
                        error_str = str(e)
                        if 'proxy' in error_str.lower() or 'timed out' in error_str.lower() or 'unable to connect' in error_str.lower():
                            log_to_text(self.log_text, f"   ⚠️ Proxy lỗi ({error_str[:50]}), đang lấy proxy mới...")
                            new_proxy = self.get_proxy()
                            if new_proxy:
                                proxies = self.get_current_proxy_dict()
                                log_to_text(self.log_text, f"   ✓ Proxy mới: {new_proxy.get('host')}:{new_proxy.get('port')}")
                                continue
                        raise
                
                if not login_success:
                    self._handle_failed(target, "Login inviter failed after retries")
                    self._set_buttons_normal()
                    return
                
                # Sau khi login xong mới tiếp tục
                
                # Xử lý target
                target_cookie = target.get('cookie', '')
                target_uid = target.get('uid', '')
                target_password = target.get('password', '')
                target_2fa = target.get('2fa', '')
                
                # Log thông tin target
                log_to_text(self.log_text, f"\n📤 XỬ LÝ ACCOUNT:")
                log_to_text(self.log_text, f"   uid: {target_uid}")
                log_to_text(self.log_text, f"   pass: {target_password}")
                log_to_text(self.log_text, f"   2fa: {target_2fa}")
                log_to_text(self.log_text, f"   cookie: {target_cookie[:30] if target_cookie else 'N/A'}...")
                
                # LUÔN LUÔN login để lấy cookie mới cho target
                if target_uid and target_password:
                    log_to_text(self.log_text, f"   🔐 Đang login target để lấy cookie mới...")
                    
                    proxies = self.get_current_proxy_dict()
                    
                    # Build session string
                    session_str = f"{target_uid}|{target_password}"
                    if target_cookie:
                        session_str += f"|{target_cookie}"
                    elif target_2fa:
                        session_str += f"|{target_2fa}"
                    
                    # Thử login với retry khi proxy lỗi
                    target_login_success = False
                    for retry in range(max_retries):
                        try:
                            result = login.login_with_session(
                                session_str=session_str,
                                proxy_dict=proxies,
                                convert_all_tokens=True,
                                region="random"
                            )
                            
                            if result and result.get('success'):
                                new_cookie = result.get('cookies', {}).get('string', '')
                                if new_cookie:
                                    target_cookie = new_cookie
                                    target['cookie'] = target_cookie
                                    log_to_text(self.log_text, f"   ✓ Login target thành công! Cookie mới: {target_cookie[:30]}...")
                                    target_login_success = True
                                    break
                                else:
                                    log_to_text(self.log_text, f"   ❌ Login target thất bại: Không lấy được cookie")
                            else:
                                error_msg = result.get('error', 'Unknown error') if result else 'Unknown error'
                                if 'proxy' in str(error_msg).lower() or 'timed out' in str(error_msg).lower():
                                    log_to_text(self.log_text, f"   ⚠️ Proxy lỗi, đang lấy proxy mới...")
                                    new_proxy = self.get_proxy()
                                    if new_proxy:
                                        proxies = self.get_current_proxy_dict()
                                        log_to_text(self.log_text, f"   ✓ Proxy mới: {new_proxy.get('host')}:{new_proxy.get('port')}")
                                        continue
                                log_to_text(self.log_text, f"   ❌ Login target thất bại: {error_msg}")
                                self._handle_failed(target, f"Login target: {error_msg}")
                                self._set_buttons_normal()
                                return
                        except Exception as e:
                            error_str = str(e)
                            if 'proxy' in error_str.lower() or 'timed out' in error_str.lower() or 'unable to connect' in error_str.lower():
                                log_to_text(self.log_text, f"   ⚠️ Proxy lỗi ({error_str[:50]}), đang lấy proxy mới...")
                                new_proxy = self.get_proxy()
                                if new_proxy:
                                    proxies = self.get_current_proxy_dict()
                                    log_to_text(self.log_text, f"   ✓ Proxy mới: {new_proxy.get('host')}:{new_proxy.get('port')}")
                                    continue
                            log_to_text(self.log_text, f"   ❌ Lỗi login target: {e}")
                            self._handle_failed(target, f"Login target error: {e}")
                            self._set_buttons_normal()
                            return
                    
                    if not target_login_success:
                        self._handle_failed(target, "Login target failed after retries")
                        self._set_buttons_normal()
                        return
                
                if not target_cookie:
                    log_to_text(self.log_text, f"   ⚠️ Không có cookie - BỎ QUA")
                    self._handle_failed(target, "No cookie")
                    self._set_buttons_normal()
                    return
                
                if not target_uid:
                    try:
                        target_uid = get_user_id_from_cookie(target_cookie)
                        target['uid'] = target_uid
                    except:
                        target_uid = f"Unknown"
                
                # ✅ CHECK: Đã là admin chưa?
                log_to_text(self.log_text, f"   🔍 Kiểm tra đã là admin chưa...")
                already_admin, status = check_is_already_admin(target_cookie, page_id, self.log_text, proxies)
                
                if already_admin:
                    if status == "already_admin":
                        log_to_text(self.log_text, f"   ⏭️ Đã là admin - Lưu vào ok.txt")
                    else:
                        log_to_text(self.log_text, f"   ⏭️ Đã có lời mời - Lưu vào ok.txt")
                    self._handle_success(target)
                    self._set_buttons_normal()
                    return
                
                # Chưa là admin → Mời
                log_to_text(self.log_text, f"   📤 Đang mời làm admin...")
                cookie_with_iuser = add_i_user_to_cookie(inviter['cookie'], page_id)
                
                result = invite_admin(cookie_with_iuser, page_id, target_uid, 
                                inviter.get('password', ''), self.log_text, proxies)
                
                # Xử lý kết quả invite
                if result == True:
                    log_to_text(self.log_text, f"   ✓ Mời thành công!")
                elif result == "already_admin":
                    log_to_text(self.log_text, f"   ⏭️ Đã là admin")
                    self._handle_success(target)
                    self._set_buttons_normal()
                    return
                elif result == "has_invite":
                    log_to_text(self.log_text, f"   ⏭️ Đã có lời mời trước đó")
                else:
                    log_to_text(self.log_text, f"   ⚠️ Mời thất bại, vẫn thử accept...")
                
                # Delay trước khi accept
                time.sleep(2)
                
                # Bước 2: Accept
                log_to_text(self.log_text, f"\n✅ BƯỚC 2: ACCEPT")
                log_to_text(self.log_text, "-"*40)
                
                # 🔓 CHẠY UNLOCK TRƯỚC KHI ACCEPT
                log_to_text(self.log_text, f"   🔓 Đang unlock bằng unlock.run_with_cookie...")
                try:
                    unlock.run_with_cookie(target_cookie)
                    log_to_text(self.log_text, f"   ✓ Unlock hoàn tất")
                except Exception as e:
                    log_to_text(self.log_text, f"   ⚠️ Unlock lỗi: {e}")
                
                # Đợi 3 giây sau unlock
                time.sleep(3)
                
                ok, msg = accept_admin(target_cookie, page_id, proxies, self.log_text)
                
                if ok:
                    # ✅ SAU KHI ACCEPT: Kiểm tra xem đã có trong danh sách page chưa
                    log_to_text(self.log_text, f"   🔍 Kiểm tra lại danh sách page...")
                    verify_profiles = get_all_profiles(target_cookie, self.log_text, max_pages=10, proxies=proxies)
                    
                    is_admin = False
                    for p in verify_profiles:
                        if str(p['id']) == str(page_id):
                            is_admin = True
                            log_to_text(self.log_text, f"   ✓ Xác nhận: Đã có trong danh sách page!")
                            break
                    
                    if is_admin:
                        log_to_text(self.log_text, f"   ✓ Accept thành công! (Đã là admin)")
                        self._handle_success(target)
                    else:
                        log_to_text(self.log_text, f"   ⚠️ Accept API OK nhưng chưa thấy trong page list - Vẫn tính OK")
                        self._handle_success(target)
                else:
                    log_to_text(self.log_text, f"   ❌ Accept thất bại: {msg}")
                    self._handle_failed(target, f"Accept failed: {msg}")
                
            except Exception as e:
                log_to_text(self.log_text, f"❌ Lỗi: {e}")
                self._handle_failed(target, f"Error: {e}")
            finally:
                self._set_buttons_disabled(False)
        
        def _handle_success(self, target):
            """Xử lý khi thành công - ghi vào ok.txt"""
            save_to_file(self.ok_file, [target], mode='a')
            self.success_count += 1
            self.refresh_invite_count()
            log_to_text(self.log_text, f"\n✅ Đã lưu vào ok.txt")
            
            self.after(0, lambda: messagebox.showinfo("Thành công", 
                f"Account thành công!\n\nUID: {target.get('uid', 'N/A')}\n\nĐã lưu vào ok.txt"))
        
        def _handle_failed(self, target, reason):
            """Xử lý khi thất bại - ghi vào failed.txt"""
            save_to_file(self.failed_file, [target], mode='a')
            self.failed_count += 1
            self.refresh_invite_count()
            log_to_text(self.log_text, f"\n❌ Đã lưu vào failed.txt (Lý do: {reason})")
            
            self.after(0, lambda: messagebox.showerror("Thất bại", 
                f"Account thất bại!\n\nUID: {target.get('uid', 'N/A')}\nLý do: {reason}\n\nĐã lưu vào failed.txt"))
        
        def _run_full_thread(self, inviter, page_id, page_name, targets):
            try:
                # LUÔN LUÔN login trong thread trước
                uid = inviter.get('uid', '')
                password = inviter.get('password', '')
                old_cookie = inviter.get('cookie', '')
                
                log_to_text(self.log_text, "🔐 Đang login tài khoản mời...")
                
                proxies = self.get_current_proxy_dict()
                
                session_str = f"{uid}|{password}"
                if old_cookie:
                    session_str += f"|{old_cookie}"
                elif inviter.get('2fa'):
                    session_str += f"|{inviter['2fa']}"
                
                result = login.login_with_session(
                    session_str=session_str,
                    proxy_dict=proxies,
                    convert_all_tokens=True,
                    region="random"
                )
                
                if result and result.get('success'):
                    new_cookie = result.get('cookies', {}).get('string', '')
                    if new_cookie:
                        inviter['cookie'] = new_cookie
                        log_to_text(self.log_text, f"   ✓ Login thành công!")
                    else:
                        log_to_text(self.log_text, "   ❌ Login thất bại: Không lấy được cookie")
                        self._set_buttons_normal()
                        return
                else:
                    error_msg = result.get('error', 'Unknown error') if result else 'Unknown error'
                    log_to_text(self.log_text, f"   ❌ Login thất bại: {error_msg}")
                    self._set_buttons_normal()
                    return
                
                # Sau khi login xong mới tiếp tục
                
                # Bước 1: Mời tất cả
                log_to_text(self.log_text, "\n📤 BƯỚC 1: MỜI TẤT CẢ TÀI KHOẢN")
                log_to_text(self.log_text, "-"*40)
                
                self.invite_results = []
                success_count = 0
                skip_count = 0
                
                for idx, target in enumerate(targets, 1):
                    target_cookie = target.get('cookie', '')
                    target_uid = target.get('uid', '')
                    target_password = target.get('password', '')
                    target_2fa = target.get('2fa', '')
                    
                    # Log thông tin target
                    log_to_text(self.log_text, f"[{idx}/{len(targets)}] Xử lý:")
                    log_to_text(self.log_text, f"   uid: {target_uid}")
                    log_to_text(self.log_text, f"   pass: {target_password}")
                    log_to_text(self.log_text, f"   2fa: {target_2fa}")
                    log_to_text(self.log_text, f"   cookie: {target_cookie[:30] if target_cookie else 'N/A'}...")
                    
                    # LUÔN LUÔN login để lấy cookie mới
                    if target_uid and target_password:
                        log_to_text(self.log_text, f"   🔐 Đang login để lấy cookie mới...")
                        
                        # Lấy proxy hiện tại đang sử dụng
                        proxies = self.get_current_proxy_dict()
                        
                        # Build session string: uid|password|cookie (để lấy datr)
                        session_str = f"{target_uid}|{target_password}"
                        if target_cookie:
                            session_str += f"|{target_cookie}"
                        elif target_2fa:
                            session_str += f"|{target_2fa}"
                        
                        try:
                            result = login.login_with_session(
                                session_str=session_str,
                                proxy_dict=proxies,
                                convert_all_tokens=True,
                                region="random"
                            )
                            
                            if result and result.get('success'):
                                new_cookie = result.get('cookies', {}).get('string', '')
                                if new_cookie:
                                    target_cookie = new_cookie
                                    target['cookie'] = target_cookie
                                    log_to_text(self.log_text, f"   ✓ Login thành công! Cookie mới: {target_cookie[:30]}...")
                                else:
                                    log_to_text(self.log_text, f"   ❌ Login thất bại: Không lấy được cookie")
                                    skip_count += 1
                                    continue
                            else:
                                error_msg = result.get('error', 'Unknown error') if result else 'Unknown error'
                                log_to_text(self.log_text, f"   ❌ Login thất bại: {error_msg}")
                                skip_count += 1
                                continue
                        except Exception as e:
                            log_to_text(self.log_text, f"   ❌ Lỗi login: {e}")
                            skip_count += 1
                            continue
                    
                    if not target_cookie:
                        log_to_text(self.log_text, f"   ⚠️ Không có cookie - BỎ QUA")
                        skip_count += 1
                        continue
                    
                    if not target_uid:
                        try:
                            target_uid = get_user_id_from_cookie(target_cookie)
                        except:
                            target_uid = f"Unknown_{idx}"
                    
                    # ✅ CHECK: Đã là admin chưa?
                    already_admin, status = check_is_already_admin(target_cookie, page_id, self.log_text, proxies)
                    
                    if already_admin:
                        if status == "already_admin":
                            log_to_text(self.log_text, f"   ⏭️ Đã là admin - BỎ QUA")
                        else:
                            log_to_text(self.log_text, f"   ⏭️ Đã có lời mời - BỎ QUA")
                        skip_count += 1
                        continue
                    
                    # Chưa là admin → Mời
                    cookie_with_iuser = add_i_user_to_cookie(inviter['cookie'], page_id)
                    
                    result = invite_admin(cookie_with_iuser, page_id, target_uid, 
                                    inviter.get('password', ''), self.log_text, proxies)
                    
                    # Xử lý kết quả
                    if result == True:
                        self.invite_results.append((page_id, target))
                        success_count += 1
                        log_to_text(self.log_text, f"   ✓ Đã mời {target_uid}")
                    elif result == "already_admin":
                        log_to_text(self.log_text, f"   ⏭️ Đã là admin - BỎ QUA")
                        skip_count += 1
                    elif result == "has_invite":
                        log_to_text(self.log_text, f"   ⏭️ Đã có lời mời - BỎ QUA")
                        skip_count += 1
                    else:
                        log_to_text(self.log_text, f"   ❌ Mời thất bại {target_uid}")
                    
                    # Delay giữa các lần mời
                    time.sleep(2)
                
                log_to_text(self.log_text, f"\n✓ Hoàn thành bước mời: {success_count} mời, {skip_count} bỏ qua")
                
                if success_count == 0:
                    self.after(0, lambda: messagebox.showinfo("Thông báo", f"Không có tài khoản nào cần mời!\n\nĐã bỏ qua: {skip_count} (đã là admin hoặc có lời mời)"))
                    self._set_buttons_disabled(False)
                    return
                
                # Bước 2: Accept tất cả
                log_to_text(self.log_text, "\n✅ BƯỚC 2: ACCEPT TẤT CẢ TÀI KHOẢN")
                log_to_text(self.log_text, "-"*40)
                
                accept_count = 0
                for idx, (pid, target) in enumerate(self.invite_results, 1):
                    target_cookie = target.get('cookie', '')
                    target_uid = target.get('uid', '')
                    
                    log_to_text(self.log_text, f"[{idx}/{len(self.invite_results)}] Accept:")
                    log_to_text(self.log_text, f"   uid: {target_uid}")
                    
                    if not target_cookie:
                        log_to_text(self.log_text, f"   ⚠️ Không có cookie - BỎ QUA")
                        continue
                    
                    # 🔓 CHẠY UNLOCK TRƯỚC KHI ACCEPT
                    log_to_text(self.log_text, f"   🔓 Đang unlock bằng unlock.run_with_cookie...")
                    try:
                        unlock.run_with_cookie(target_cookie)
                        log_to_text(self.log_text, f"   ✓ Unlock hoàn tất")
                    except Exception as e:
                        log_to_text(self.log_text, f"   ⚠️ Unlock lỗi: {e}")
                    
                    # Đợi 3 giây sau unlock
                    time.sleep(3)
                    
                    if not target_uid:
                        try:
                            target_uid = get_user_id_from_cookie(target_cookie)
                        except:
                            target_uid = f"Unknown_{idx}"
                    
                    ok, msg = accept_admin(target_cookie, pid, proxies, self.log_text)
                    
                    if ok:
                        # ✅ SAU KHI ACCEPT: Kiểm tra xem đã có trong danh sách page chưa
                        log_to_text(self.log_text, f"   🔍 Kiểm tra lại danh sách page...")
                        verify_profiles = get_all_profiles(target_cookie, self.log_text, max_pages=10, proxies=proxies)
                        
                        is_admin = False
                        for p in verify_profiles:
                            if str(p['id']) == str(pid):
                                is_admin = True
                                log_to_text(self.log_text, f"   ✓ Xác nhận: Đã có trong danh sách page!")
                                break
                        
                        if is_admin:
                            accept_count += 1
                            log_to_text(self.log_text, f"   ✓ Accept thành công! (Đã là admin)")
                        else:
                            log_to_text(self.log_text, f"   ⚠️ Accept API OK nhưng chưa thấy trong page list")
                    else:
                        log_to_text(self.log_text, f"   ❌ Accept thất bại: {msg}")
                    
                    time.sleep(2)
                
                log_to_text(self.log_text, "\n" + "="*60)
                log_to_text(self.log_text, f"✅ HOÀN THÀNH! Mời: {success_count}, Accept: {accept_count}")
                log_to_text(self.log_text, "="*60)
                
                self.after(0, lambda: messagebox.showinfo("Thành công", 
                    f"✅ Hoàn thành!\n\nMời: {success_count}/{len(targets)}\nAccept: {accept_count}/{len(self.invite_results)}"))
                
            except Exception as e:
                log_to_text(self.log_text, f"❌ Lỗi: {e}")
                self.after(0, lambda: messagebox.showerror("Lỗi", str(e)))
            finally:
                self.after(0, lambda: self._set_buttons_disabled(False))
        
        def invite_only(self):
            """Chỉ mời, không accept"""
            inviter = self.parse_inviter_info()
            if not inviter:
                messagebox.showwarning("Cảnh báo", "Vui lòng nhập tài khoản mời!")
                return
            
            page_info = self.get_selected_page()
            if not page_info:
                messagebox.showwarning("Cảnh báo", "Vui lòng chọn page!")
                return
            
            targets = self.get_target_list()
            if not targets:
                messagebox.showwarning("Cảnh báo", "Vui lòng nhập danh sách cần mời!")
                return
            
            page_id, page_name = page_info
            
            self._set_buttons_disabled(True)
            
            log_to_text(self.log_text, "\n📤 CHẾ ĐỘ CHỈ MỜI")
            
            # Truyền inviter chưa login để thread tự login
            thread = threading.Thread(target=self._invite_thread, 
                                      args=(inviter, page_id, targets))
            thread.daemon = True
            thread.start()
        
        def _invite_thread(self, inviter, page_id, targets):
            try:
                # LUÔN LUÔN login trong thread trước
                uid = inviter.get('uid', '')
                password = inviter.get('password', '')
                old_cookie = inviter.get('cookie', '')
                
                log_to_text(self.log_text, "🔐 Đang login tài khoản mời...")
                
                proxies = self.get_current_proxy_dict()
                
                session_str = f"{uid}|{password}"
                if old_cookie:
                    session_str += f"|{old_cookie}"
                elif inviter.get('2fa'):
                    session_str += f"|{inviter['2fa']}"
                
                result = login.login_with_session(
                    session_str=session_str,
                    proxy_dict=proxies,
                    convert_all_tokens=True,
                    region="random"
                )
                
                if result and result.get('success'):
                    new_cookie = result.get('cookies', {}).get('string', '')
                    if new_cookie:
                        inviter['cookie'] = new_cookie
                        log_to_text(self.log_text, f"   ✓ Login thành công!")
                    else:
                        log_to_text(self.log_text, "   ❌ Login thất bại: Không lấy được cookie")
                        self._set_buttons_normal()
                        return
                else:
                    error_msg = result.get('error', 'Unknown error') if result else 'Unknown error'
                    log_to_text(self.log_text, f"   ❌ Login thất bại: {error_msg}")
                    self._set_buttons_normal()
                    return
                
                # Sau khi login xong mới tiếp tục
                log_to_text(self.log_text, "🌐 Đang sử dụng Proxy...")
                
                if proxies:
                    log_to_text(self.log_text, f"🌐 Đang sử dụng Proxy...")
                else:
                    log_to_text(self.log_text, f"⚠️ Không sử dụng Proxy")
                
                success = 0
                skip = 0
                self.invite_results = []
                
                for idx, target in enumerate(targets, 1):
                    target_cookie = target.get('cookie', '')
                    target_uid = target.get('uid', '')
                    target_password = target.get('password', '')
                    target_2fa = target.get('2fa', '')
                    
                    # Log thông tin target
                    log_to_text(self.log_text, f"[{idx}/{len(targets)}] Xử lý:")
                    log_to_text(self.log_text, f"   uid: {target_uid}")
                    log_to_text(self.log_text, f"   pass: {target_password}")
                    log_to_text(self.log_text, f"   2fa: {target_2fa}")
                    log_to_text(self.log_text, f"   cookie: {target_cookie[:30] if target_cookie else 'N/A'}...")
                    
                    # LUÔN LUÔN login để lấy cookie mới
                    if target_uid and target_password:
                        log_to_text(self.log_text, f"   🔐 Đang login để lấy cookie mới...")
                        
                        # Lấy proxy hiện tại đang sử dụng
                        proxies = self.get_current_proxy_dict()
                        
                        # Build session string: uid|password|cookie (để lấy datr)
                        session_str = f"{target_uid}|{target_password}"
                        if target_cookie:
                            session_str += f"|{target_cookie}"
                        elif target_2fa:
                            session_str += f"|{target_2fa}"
                        
                        try:
                            result = login.login_with_session(
                                session_str=session_str,
                                proxy_dict=proxies,
                                convert_all_tokens=True,
                                region="random"
                            )
                            
                            if result and result.get('success'):
                                new_cookie = result.get('cookies', {}).get('string', '')
                                if new_cookie:
                                    target_cookie = new_cookie
                                    target['cookie'] = target_cookie
                                    log_to_text(self.log_text, f"   ✓ Login thành công! Cookie mới: {target_cookie[:30]}...")
                                else:
                                    log_to_text(self.log_text, f"   ❌ Login thất bại: Không lấy được cookie")
                                    skip += 1
                                    continue
                            else:
                                error_msg = result.get('error', 'Unknown error') if result else 'Unknown error'
                                log_to_text(self.log_text, f"   ❌ Login thất bại: {error_msg}")
                                skip += 1
                                continue
                        except Exception as e:
                            log_to_text(self.log_text, f"   ❌ Lỗi login: {e}")
                            skip += 1
                            continue
                    
                    if not target_cookie:
                        log_to_text(self.log_text, f"   ⚠️ Không có cookie - BỎ QUA")
                        skip += 1
                        continue
                    
                    if not target_uid:
                        try:
                            target_uid = get_user_id_from_cookie(target_cookie)
                        except:
                            target_uid = f"Unknown_{idx}"
                    
                    # ✅ CHECK: Đã là admin chưa?
                    already_admin, status = check_is_already_admin(target_cookie, page_id, self.log_text, proxies)
                    
                    if already_admin:
                        if status == "already_admin":
                            log_to_text(self.log_text, f"   ⏭️ Đã là admin - BỎ QUA")
                        else:
                            log_to_text(self.log_text, f"   ⏭️ Đã có lời mời - BỎ QUA")
                        skip += 1
                        continue
                    
                    cookie_with_iuser = add_i_user_to_cookie(inviter['cookie'], page_id)
                    
                    result = invite_admin(cookie_with_iuser, page_id, target_uid,
                                    inviter.get('password', ''), self.log_text, proxies)
                    
                    if result == True:
                        self.invite_results.append((page_id, target))
                        success += 1
                        log_to_text(self.log_text, f"   ✓ OK")
                    elif result == "already_admin":
                        log_to_text(self.log_text, f"   ⏭️ Đã là admin")
                        skip += 1
                    elif result == "has_invite":
                        log_to_text(self.log_text, f"   ⏭️ Đã có lời mời")
                        skip += 1
                    else:
                        log_to_text(self.log_text, f"   ❌ Thất bại")
                    
                    time.sleep(2)
                
                self.after(0, lambda: messagebox.showinfo("Thành công", 
                    f"Đã mời: {success}\nBỏ qua (đã là admin): {skip}\n\nLưu ý: Cần accept thủ công hoặc bấm 'Chỉ Accept' để hoàn tất!"))
                
            except Exception as e:
                self.after(0, lambda: messagebox.showerror("Lỗi", str(e)))
            finally:
                self.after(0, lambda: self._set_buttons_disabled(False))
        
        def accept_only(self):
            """Chỉ accept các tài khoản đã mời"""
            targets = self.get_target_list()
            if not targets:
                messagebox.showwarning("Cảnh báo", "Vui lòng nhập danh sách cần accept!")
                return
            
            # Lấy page từ selection hoặc dùng page đầu tiên
            page_info = self.get_selected_page()
            if not page_info:
                # Thử lấy từ target đầu tiên
                try:
                    page_id = get_user_id_from_cookie(targets[0])
                except:
                    messagebox.showwarning("Cảnh báo", "Vui lòng chọn page!")
                    return
            else:
                page_id, _ = page_info
            
            self._set_buttons_disabled(True)
            
            log_to_text(self.log_text, "\n✅ CHẾ ĐỘ CHỈ ACCEPT")
            
            thread = threading.Thread(target=self._accept_thread, args=(page_id, targets))
            thread.daemon = True
            thread.start()
        
        def _accept_thread(self, page_id, targets):
            try:
                # Lấy proxy
                proxies = self.get_current_proxy_dict()
                
                if proxies:
                    log_to_text(self.log_text, f"🌐 Đang sử dụng Proxy...")
                else:
                    log_to_text(self.log_text, f"⚠️ Không sử dụng Proxy")
                
                success = 0
                
                for idx, target in enumerate(targets, 1):
                    target_cookie = target.get('cookie', '')
                    target_uid = target.get('uid', '')
                    target_password = target.get('password', '')
                    target_2fa = target.get('2fa', '')
                    
                    # Log thông tin target
                    log_to_text(self.log_text, f"[{idx}/{len(targets)}] Accept:")
                    log_to_text(self.log_text, f"   uid: {target_uid}")
                    log_to_text(self.log_text, f"   pass: {target_password}")
                    log_to_text(self.log_text, f"   2fa: {target_2fa}")
                    log_to_text(self.log_text, f"   cookie: {target_cookie[:30] if target_cookie else 'N/A'}...")
                    
                    # LUÔN LUÔN login để lấy cookie mới
                    if target_uid and target_password:
                        log_to_text(self.log_text, f"   🔐 Đang login để lấy cookie mới...")
                        
                        # Lấy proxy hiện tại đang sử dụng
                        proxies = self.get_current_proxy_dict()
                        
                        # Build session string: uid|password|cookie (để lấy datr)
                        session_str = f"{target_uid}|{target_password}"
                        if target_cookie:
                            session_str += f"|{target_cookie}"
                        elif target_2fa:
                            session_str += f"|{target_2fa}"
                        
                        try:
                            result = login.login_with_session(
                                session_str=session_str,
                                proxy_dict=proxies,
                                convert_all_tokens=True,
                                region="random"
                            )
                            
                            if result and result.get('success'):
                                new_cookie = result.get('cookies', {}).get('string', '')
                                if new_cookie:
                                    target_cookie = new_cookie
                                    target['cookie'] = target_cookie
                                    log_to_text(self.log_text, f"   ✓ Login thành công! Cookie mới: {target_cookie[:30]}...")
                                else:
                                    log_to_text(self.log_text, f"   ❌ Login thất bại: Không lấy được cookie")
                                    continue
                            else:
                                error_msg = result.get('error', 'Unknown error') if result else 'Unknown error'
                                log_to_text(self.log_text, f"   ❌ Login thất bại: {error_msg}")
                                continue
                        except Exception as e:
                            log_to_text(self.log_text, f"   ❌ Lỗi login: {e}")
                            continue
                    
                    if not target_cookie:
                        log_to_text(self.log_text, f"   ⚠️ Không có cookie - BỎ QUA")
                        continue
                    
                    # 🔓 CHẠY UNLOCK TRƯỚC KHI ACCEPT
                    log_to_text(self.log_text, f"   🔓 Đang unlock bằng unlock.run_with_cookie...")
                    try:
                        unlock.run_with_cookie(target_cookie)
                        log_to_text(self.log_text, f"   ✓ Unlock hoàn tất")
                    except Exception as e:
                        log_to_text(self.log_text, f"   ⚠️ Unlock lỗi: {e}")
                    
                    # Đợi 3 giây sau unlock
                    time.sleep(3)
                    
                    if not target_uid:
                        try:
                            target_uid = get_user_id_from_cookie(target_cookie)
                        except:
                            target_uid = f"Unknown_{idx}"
                    
                    ok, msg = accept_admin(target_cookie, page_id, proxies, self.log_text)
                    
                    if ok:
                        # ✅ SAU KHI ACCEPT: Kiểm tra xem đã có trong danh sách page chưa
                        log_to_text(self.log_text, f"   🔍 Kiểm tra lại danh sách page...")
                        verify_profiles = get_all_profiles(target_cookie, self.log_text, max_pages=10, proxies=proxies)
                        
                        is_admin = False
                        for p in verify_profiles:
                            if str(p['id']) == str(page_id):
                                is_admin = True
                                log_to_text(self.log_text, f"   ✓ Xác nhận: Đã có trong danh sách page!")
                                break
                        
                        if is_admin:
                            success += 1
                            log_to_text(self.log_text, f"   ✓ OK (Đã là admin)")
                        else:
                            log_to_text(self.log_text, f"   ⚠️ Accept API OK nhưng chưa thấy trong page list")
                    else:
                        log_to_text(self.log_text, f"   ❌ {msg}")
                    
                    time.sleep(2)
                
                self.after(0, lambda: messagebox.showinfo("Thành công", 
                    f"Đã accept {success}/{len(targets)} tài khoản"))
                
            except Exception as e:
                self.after(0, lambda: messagebox.showerror("Lỗi", str(e)))
            finally:
                self.after(0, lambda: self._set_buttons_disabled(False))
        
        def _set_buttons_disabled(self, disabled):
            state = "disabled" if disabled else "normal"
            self.start_btn.configure(state=state)
            self.load_btn.configure(state=state)
        
        def _set_buttons_normal(self):
            """Đặt lại trạng thái nút về bình thường"""
            self._set_buttons_disabled(False)
        
        # ================== PROXY METHODS ==================
        def toggle_proxy_config(self):
            """Bật/tắt cấu hình proxy"""
            enabled = self.proxy_enabled.get()
            self.proxy_config["enabled"] = enabled
            
            if enabled:
                state = "normal"
            else:
                state = "disabled"
            
            self.api_keys_text.configure(state=state)
        
        def get_proxy(self):
            """Lấy proxy từ API"""
            if not self.proxy_enabled.get():
                messagebox.showwarning("Cảnh báo", "Vui lòng bật sử dụng Proxy trước!")
                return None
            
            # Luôn dùng API Proxy
            self.proxy_config["use_api"] = True
            
            # Lấy từ API
            api_keys_text = self.api_keys_text.get("1.0", "end").strip()
            api_keys = [k.strip() for k in api_keys_text.split('\n') if k.strip()]
            
            if not api_keys:
                api_keys = PROXY_API_KEYS
            
            region = "random"
            
            self.proxy_config["api_keys"] = api_keys
            self.proxy_config["region"] = region
            
            # Gọi API lấy proxy (đồng bộ)
            proxy_info = get_proxy_with_fallback(api_keys, region, self.log_text, False)
            
            if proxy_info:
                self.proxy_config["current_proxy"] = proxy_info
                proxy_str = f"{proxy_info.get('host')}:{proxy_info.get('port')}"
                location = proxy_info.get('location', '')
                
                # Auto-save config
                self._auto_save_config(api_keys)
                
                self.current_proxy_label.configure(
                    text=f"✓ Proxy: {proxy_str} ({location})",
                    text_color="#28A745"
                )
                log_to_text(self.log_text, f"✅ Đã lấy proxy: {proxy_str} ({location})")
                return proxy_info
            else:
                self.current_proxy_label.configure(
                    text="❌ Không lấy được Proxy",
                    text_color="#DC3545"
                )
                log_to_text(self.log_text, "❌ Không lấy được proxy từ bất kỳ key nào!")
                return None
        
        def _auto_save_config(self, api_keys: list):
            """Tự động lưu config"""
            config_path = "proxy_config.json"
            region = "random"
            
            config = {
                "api_keys": api_keys,
                "region": region,
                "enabled": self.proxy_enabled.get()
            }
            
            try:
                with open(config_path, 'w', encoding='utf-8') as f:
                    json.dump(config, f, indent=2, ensure_ascii=False)
            except:
                pass
        
        def save_proxy_config(self):
            """Lưu cấu hình proxy ra file"""
            config_path = "proxy_config.json"
            
            api_keys_text = self.api_keys_text.get("1.0", "end").strip()
            api_keys = [k.strip() for k in api_keys_text.split('\n') if k.strip()]
            if not api_keys:
                api_keys = PROXY_API_KEYS
            
            region = "random"
            
            config = {
                "api_keys": api_keys,
                "region": region,
                "enabled": self.proxy_enabled.get()
            }
            
            try:
                with open(config_path, 'w', encoding='utf-8') as f:
                    json.dump(config, f, indent=2, ensure_ascii=False)
                messagebox.showinfo("Thành công", f"Đã lưu cấu hình proxy vào:\n{config_path}")
            except Exception as e:
                messagebox.showerror("Lỗi", f"Không lưu được config: {e}")
        
        def load_proxy_config(self):
            """Tải cấu hình proxy từ file"""
            config_path = "proxy_config.json"
            
            if not os.path.exists(config_path):
                messagebox.showwarning("Cảnh báo", "File cấu hình không tồn tại!")
                return
            
            try:
                with open(config_path, 'r', encoding='utf-8') as f:
                    config = json.load(f)
                
                # Load API keys
                api_keys = config.get("api_keys", PROXY_API_KEYS)
                self.api_keys_text.delete("1.0", "end")
                self.api_keys_text.insert("1.0", '\n'.join(api_keys))
                
                # Load region (cố định random)
                region = "random"
                
                # Load enabled
                enabled = config.get("enabled", False)
                self.proxy_enabled.select() if enabled else self.proxy_enabled.deselect()
                self.toggle_proxy_config()
                
                messagebox.showinfo("Thành công", "Đã tải cấu hình proxy!")
                
            except Exception as e:
                messagebox.showerror("Lỗi", f"Không đọc được config: {e}")
                
                messagebox.showinfo("Thành công", "Đã tải cấu hình proxy!")
                
            except Exception as e:
                messagebox.showerror("Lỗi", f"Không đọc được config: {e}")
        
        def get_current_proxy_dict(self):
            """Lấy proxy dict cho requests - tự động lấy proxy nếu chưa có"""
            if not self.proxy_config.get("enabled"):
                return None
            
            proxy = self.proxy_config.get("current_proxy")
            if not proxy:
                # Tự động lấy proxy mới
                log_to_text(self.log_text, "🔄 Chưa có proxy, đang tự động lấy...")
                proxy = self.get_proxy()
                if not proxy:
                    return None
            
            http_proxy = proxy.get("http", "")
            if not http_proxy:
                # Tự động lấy proxy mới
                log_to_text(self.log_text, "🔄 Proxy hết hạn, đang tự động lấy...")
                proxy = self.get_proxy()
                if not proxy:
                    return None
            
            return build_proxy_dict(http_proxy)
        
        def clear_log(self):
            self.log_text.delete("1.0", "end")


# ================== MAIN CLI ==================
def main():
    parser = argparse.ArgumentParser(description='Mời + Accept Admin (Nhiều tài khoản)')
    parser.add_argument('--inviter', '-i', type=str, help='File chứa tài khoản mời (uid|password|cookie)')
    parser.add_argument('--targets', '-t', type=str, help='File chứa danh sách cookie cần mời')
    parser.add_argument('--page', '-p', type=int, default=None, help='Số thứ tự page')
    parser.add_argument('--gui', action='store_true', help='Chạy GUI')
    args = parser.parse_args()
    
    if args.gui or HAS_GUI:
        if HAS_GUI:
            app = FacebookAdminApp()
            app.mainloop()
        else:
            print("⚠️ CustomTkinter chưa được cài đặt!")
        return
    
    # CLI mode
    if not args.inviter or not args.targets:
        print("""
📖 Cách sử dụng CLI:
  python accept_fixed.py --inviter inviter.txt --targets targets.txt --page 1

📝 Định dạng file:
  
  inviter.txt (tài khoản mời):
    uid|password|cookie
    hoặc
    uid|cookie (không cần password)
    
  targets.txt (danh sách cần mời - mỗi dòng 1 cookie):
    c_user=xxx; xs=xxx;...
    c_user=yyy; xs=yyy;...

📌 Ví dụ:
  python accept_fixed.py --gui  # Chạy giao diện
        """)
        return
    
    # Đọc file inviter
    try:
        with open(args.inviter, 'r', encoding='utf-8') as f:
            inviter_line = f.readline().strip()
            inviter = parse_account_line(inviter_line)
    except Exception as e:
        print(f"❌ Lỗi đọc file inviter: {e}")
        return
    
    if not inviter or not inviter.get('cookie'):
        print("❌ File inviter không hợp lệ!")
        return
    
    # Đọc file targets
    try:
        with open(args.targets, 'r', encoding='utf-8') as f:
            lines = [line.strip() for line in f if line.strip() and not line.strip().startswith('#')]
            targets = []
            for line in lines:
                parsed = parse_account_line(line)
                if parsed:
                    targets.append(parsed)
    except Exception as e:
        print(f"❌ Lỗi đọc file targets: {e}")
        return
    
    print("=" * 60)
    print("  MỜI + ACCEPT ADMIN - NHIỀU TÀI KHOẢN")
    print("=" * 60)
    print(f"\n📋 Thông tin:")
    print(f"   Tài khoản mời: {inviter['uid']}")
    print(f"   Số tài khoản cần mời: {len(targets)}")
    print()
    
    # Load pages
    profiles = get_all_profiles(inviter['cookie'])
    if not profiles:
        print("❌ Không lấy được danh sách page!")
        return
    
    # Chọn page
    c_user = get_user_id_from_cookie(inviter['cookie'])
    pages = [p for p in profiles if p['id'] != c_user]
    
    print("📋 Danh sách Page:")
    for idx, p in enumerate(pages):
        print(f"[{idx + 1}] {p['name']} (ID: {p['id']})")
    
    if args.page:
        page_idx = args.page - 1
    else:
        page_idx = int(input("\n👉 Chọn page (số): ")) - 1
    
    if page_idx < 0 or page_idx >= len(pages):
        print("❌ Page không hợp lệ!")
        return
    
    selected_page = pages[page_idx]
    print(f"\n✅ Đã chọn: {selected_page['name']}")
    
    # Bước 1: Mời tất cả
    print("\n" + "="*50)
    print("📤 BƯỚC 1: MỜI TẤT CẢ")
    print("="*50)
    
    invite_results = []
    for idx, target in enumerate(targets, 1):
        target_cookie = target.get('cookie', '')
        target_uid = target.get('uid', '')
        
        print(f"[{idx}/{len(targets)}] Mời {target_uid}...", end=" ")
        
        if not target_cookie:
            print("⚠️ Không có cookie - BỎ QUA")
            continue
        
        if not target_uid:
            try:
                target_uid = get_user_id_from_cookie(target_cookie)
            except:
                target_uid = f"Unknown_{idx}"
        
        cookie_with_iuser = add_i_user_to_cookie(inviter['cookie'], selected_page['id'])
        
        result = invite_admin(cookie_with_iuser, selected_page['id'], target_uid, 
                         inviter.get('password', ''))
        
        if result == True:
            invite_results.append((selected_page['id'], target))
            print("✓ OK")
        elif result == "already_admin":
            print("⏭️ Đã là admin")
        elif result == "has_invite":
            print("⏭️ Đã có lời mời")
        else:
            print("❌ Thất bại")
        
        time.sleep(2)
    
    print(f"\n✓ Hoàn thành mời: {len(invite_results)}/{len(targets)}")
    
    # Bước 2: Accept tất cả
    print("\n" + "="*50)
    print("✅ BƯỚC 2: ACCEPT TẤT CẢ")
    print("="*50)
    
    for idx, (page_id, target) in enumerate(invite_results, 1):
        target_cookie = target.get('cookie', '')
        target_uid = target.get('uid', '')
        
        if not target_uid:
            target_uid = get_user_id_from_cookie(target_cookie)
        
        print(f"[{idx}/{len(invite_results)}] Accept {target_uid}...", end=" ")
        
        # 🔓 CHẠY UNLOCK TRƯỚC KHI ACCEPT
        print(f"\n   🔓 Đang unlock bằng unlock.run_with_cookie...")
        try:
            unlock.run_with_cookie(target_cookie)
            print(f"   ✓ Unlock hoàn tất")
        except Exception as e:
            print(f"   ⚠️ Unlock lỗi: {e}")
        
        # Đợi 3 giây sau unlock
        time.sleep(3)
        
        ok, msg = accept_admin(target_cookie, page_id)
        
        if ok:
            # ✅ SAU KHI ACCEPT: Kiểm tra xem đã có trong danh sách page chưa
            print(f"   🔍 Kiểm tra lại danh sách page...")
            verify_profiles = get_all_profiles(target_cookie, None, max_pages=10)
            
            is_admin = False
            for p in verify_profiles:
                if str(p['id']) == str(page_id):
                    is_admin = True
                    print(f"   ✓ Xác nhận: Đã có trong danh sách page!")
                    break
            
            if is_admin:
                print("✓ OK (Đã là admin)")
            else:
                print(f"   ⚠️ Accept API OK nhưng chưa thấy trong page list")
        else:
            print(f"❌ {msg}")
        
        time.sleep(2)
    
    print("\n" + "="*50)
    print("✅ HOÀN THÀNH!")
    print("="*50)

if __name__ == "__main__":
    main()
