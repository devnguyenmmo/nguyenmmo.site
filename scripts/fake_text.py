# create_group_post_comment.py
# -*- coding: utf-8 -*-

import requests
import json
import re
import os
import sys
import random
import base64
import time
from typing import Optional

# ======================= CẤU HÌNH =======================

COOKIE = ""  # ĐIỀN COOKIE FULL Ở ĐÂY

GROUP_NAME = "new group fb2"   # Tên group khi tạo
GROUP_PRIVACY = "PUBLIC"       # PUBLIC hoặc PRIVATE (giữ nguyên format như request thật)

POST_TEXT = "xin chào"         # Nội dung bài viết đầu tiên trong group
COMMENT_TEXT = "Lon"           # Phần văn bản cố định đầu mỗi comment

IMG_DIR = os.environ.get("IMG_DIR", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "img"))  # Thư mục chứa ảnh comment

# ========================================================


def clean_fb_response(resp_text: str) -> str:
    """Bỏ prefix 'for (;;);' trong response của Facebook (nếu có)."""
    if resp_text.startswith('for (;;);'):
        return resp_text[len('for (;;);'):]
    return resp_text


def get_user_id_from_cookie(cookie: str) -> str:
    m = re.search(r'c_user=(\d+);', cookie)
    if not m:
        raise ValueError("Không tìm thấy c_user trong COOKIE")
    return m.group(1)


def extract_tokens_from_html(html: str):
    """
    Lấy fb_dtsg, lsd, jazoest từ HTML (/groups/create/).
    """
    fb_dtsg_match = re.search(r'"DTSGInitialData",\[\],\{"token":"(.*?)"\}', html)
    lsd_match = re.search(r'"LSD",\[\],\{"token":"(.*?)"\}', html)
    jazoest_match = re.search(r"jazoest=(\d+)", html)

    if not (fb_dtsg_match and lsd_match and jazoest_match):
        raise ValueError("Không tìm được fb_dtsg / lsd / jazoest trong HTML.")

    fb_dtsg = fb_dtsg_match.group(1)
    lsd = lsd_match.group(1)
    jazoest = jazoest_match.group(1)
    return fb_dtsg, lsd, jazoest


def get_tokens_from_groups_create(cookie: str):
    """
    GET https://www.facebook.com/groups/create/ để lấy fb_dtsg / lsd / jazoest.
    """
    url = "https://www.facebook.com/groups/create/"
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                      'AppleWebKit/537.36 (KHTML, like Gecko) '
                      'Chrome/143.0.0.0 Safari/537.36 Edg/143.0.0.0',
        'Content-Type': 'application/x-www-form-urlencoded',
        'sec-ch-ua-full-version-list': '"Microsoft Edge";v="143.0.3650.75", "Chromium";v="143.0.7499.41", "Not A(Brand";v="24.0.0.0"',
        'sec-ch-ua-platform': '"Windows"',
        'sec-ch-ua': '"Microsoft Edge";v="143", "Chromium";v="143", "Not A(Brand";v="24"',
        'sec-ch-ua-mobile': '?0',
        'sec-ch-ua-model': '""',
        'sec-ch-prefers-color-scheme': 'dark',
        'sec-ch-ua-platform-version': '"15.0.0"',
        'origin': 'https://www.facebook.com',
        'sec-fetch-site': 'same-origin',
        'sec-fetch-mode': 'cors',
        'sec-fetch-dest': 'empty',
        'referer': 'https://www.facebook.com/groups/create/',
        'accept-language': 'vi,en;q=0.9',
        'accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7',
        'Cookie': cookie
    }

    resp = requests.get(url, headers=headers)
    if resp.status_code != 200:
        raise RuntimeError(f"GET /groups/create/ lỗi: {resp.status_code}")

    fb_dtsg, lsd, jazoest = extract_tokens_from_html(resp.text)
    print(f"[+] Token: fb_dtsg={fb_dtsg[:8]}..., lsd={lsd}, jazoest={jazoest}")
    return fb_dtsg, lsd, jazoest


# ========== MULTI STYLE PER CHAR ==========

BASE = "abcdefghijklmnopqrstuvwxyz"


def build_map(styled_alphabet: str) -> dict:
    """Tạo dict mapping từ 'a'..'z' sang styled_alphabet."""
    mapping = {}
    for normal, styled in zip(BASE, styled_alphabet):
        mapping[normal] = styled
    return mapping


# ====== CÁC BẢNG PHONG CHỮ CHO A–Z ======
MAP_DOUBLE_STRUCK = build_map("𝕒𝕓𝕔𝕕𝕖𝕗𝕘𝕙𝕚𝕛𝕜𝕝𝕞𝕟𝕠𝕡𝕢𝕣𝕤𝕥𝕦𝕧𝕨𝕩𝕪𝕫")   # 𝕡𝕙𝕒́𝕔 𝕥𝕙𝕒̉𝕠
MAP_BLACKLETTER   = build_map("𝖆𝖇𝖈𝖉𝖊𝖋𝖌𝖍𝖎𝖏𝖐𝖑𝖒𝖓𝖔𝖕𝖖𝖗𝖘𝖙𝖚𝖛𝖜𝖝𝖞𝖟")   # 𝖛𝖆̆𝖓 𝖇𝖆̉𝖓 𝖈𝖚̃
MAP_SCRIPT        = build_map("𝓪𝓫𝓬𝓭𝓮𝓯𝓰𝓱𝓲𝓳𝓴𝓵𝓶𝓷𝓸𝓹𝓺𝓻𝓼𝓽𝓾𝓿𝔀𝔁𝔂𝔃")   # 𝓬𝓱𝓾̛̃ 𝓽𝓱𝓪̉𝓸
MAP_BOLD_SANS     = build_map("𝙖𝙗𝙘𝙙𝙚𝙛𝙜𝙝𝙞𝙟𝙠𝙡𝙢𝙣𝙤𝙥𝙦𝙧𝙨𝙩𝙪𝙫𝙬𝙭𝙮𝙯")   # 𝙄𝙣 𝙙𝙖̣̂𝙢
MAP_MONO          = build_map("𝚊𝚋𝚌𝚍𝚎𝚏𝚐𝚑𝚒𝚓𝚔𝚕𝚖𝚗𝚘𝚙𝚚𝚛𝚜𝚝𝚞𝚟𝚠𝚡𝚢𝚣")   # 𝚙𝚑𝚘̂𝚗𝚐 𝚌𝚑𝚞̛̃ 𝚜𝚎𝚛𝚒𝚏
MAP_SMALL_CAPS    = build_map("ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀsᴛᴜᴠᴡxʏᴢ")           # ᴄʜᴜ̛̃ ʜᴏᴀ ɴʜᴏ̉
MAP_NEG_SQUARE    = build_map("🅐🅑🅒🅓🅔🅕🅖🅗🅘🅙🅚🅛🅜🅝🅞🅟🅠🅡🅢🅣🅤🅥🅦🅧🅨🅩")   # 🅥🅐̆🅝...
MAP_CIRCLED       = build_map("ⓐⓑⓒⓓⓔⓕⓖⓗⓘⓙⓚⓛⓜⓝⓞⓟⓠⓡⓢⓣⓤⓥⓦⓧⓨⓩ")   # ⓑⓐ̉ⓝ...
MAP_SUPERSCRIPT   = build_map("ᵃᵇᶜᵈᵉᶠᵍʰⁱʲᵏˡᵐⁿᵒᵖᵠʳˢᵗᵘᵛʷˣʸᶻ")           # ᶜʰⁱ̉ ˢᵒ̂́ ᵗʳᵉ̂ⁿ

STYLE_MAPS = [
    MAP_DOUBLE_STRUCK,
    MAP_BLACKLETTER,
    MAP_SCRIPT,
    MAP_BOLD_SANS,
    MAP_MONO,
    MAP_SMALL_CAPS,
    MAP_NEG_SQUARE,
    MAP_CIRCLED,
    MAP_SUPERSCRIPT,
]


def random_style_char(ch: str) -> str:
    """Đổi 1 ký tự sang 1 style ngẫu nhiên (nếu là a-z), ngược lại giữ nguyên."""
    lower = ch.lower()
    if lower in BASE:
        m = random.choice(STYLE_MAPS)
        styled = m[lower]
        return styled
    else:
        return ch


def multi_style_per_char(text: str) -> str:
    """Mỗi ký tự chữ cái trong text dùng 1 style random khác nhau."""
    return ''.join(random_style_char(ch) for ch in text)


def get_random_image_from_folder(folder: str) -> Optional[str]:
    """Chọn ngẫu nhiên 1 ảnh trong folder (jpg/jpeg/png/jfif)."""
    if not os.path.isdir(folder):
        print(f"❌ Thư mục ảnh không tồn tại: {folder}")
        return None

    exts = (".jpg", ".jpeg", ".png", ".jfif")
    files = [os.path.join(folder, f) for f in os.listdir(folder)
             if f.lower().endswith(exts)]

    if not files:
        print(f"❌ Không tìm thấy file ảnh (jpg/jpeg/png/jfif) trong: {folder}")
        return None

    img_path = random.choice(files)
    print(f"[+] Chọn ảnh ngẫu nhiên: {img_path}")
    return img_path


# =============== PARSE ID TỪ RESPONSE ===============

def extract_group_id_from_response(resp_text: str) -> Optional[str]:
    """
    Lấy group_id từ response create group.
    Thử parse JSON, nếu fail thì regex fallback.
    """
    txt = clean_fb_response(resp_text)
    try:
        data = json.loads(txt)
        d = data.get("data", {})

        # Thử vài key khả năng cao
        for key in ["group_create", "groups_comet_group_create", "create_group"]:
            if key in d:
                g = d[key].get("group") if isinstance(d[key], dict) else None
                if g and isinstance(g, dict) and "id" in g:
                    return g["id"]
    except Exception:
        pass

    # Fallback regex
    m = re.search(r'"__typename":"Group","id":"(\d+)"', txt)
    if m:
        return m.group(1)

    m = re.search(r'"group":{"id":"(\d+)"', txt)
    if m:
        return m.group(1)

    return None


def extract_post_id_from_response(resp_text: str) -> Optional[str]:
    """
    Lấy post_id/legacy_story_hideable_id từ JSON response.
    Ưu tiên:
      1) data.story_create.post_id (nếu != null)
      2) data.story_create.story.legacy_story_hideable_id
      3) bóc từ story.url: .../permalink/<post_id>/
      4) fallback regex
    """
    txt = clean_fb_response(resp_text)

    try:
        data = json.loads(txt)
        sc = data.get("data", {}).get("story_create", {})

        pid = sc.get("post_id")
        if pid:
            return pid

        story = sc.get("story") or {}
        pid = story.get("legacy_story_hideable_id")
        if pid:
            return pid

        url = story.get("url")
        if url:
            m = re.search(r"/permalink/(\d+)/", url)
            if m:
                return m.group(1)
    except Exception:
        pass

    m = re.search(r'"post_id":"(\d+)"', txt)
    if m:
        return m.group(1)

    m = re.search(r'"legacy_story_hideable_id":"(\d+)"', txt)
    if m:
        return m.group(1)

    return None


# =============== CLASS COMMENT / UPLOAD ===============

class requests_fb:
    def __init__(self, cookie: str):
        self.httpx = requests.Session()
        self.cookie = cookie
        self.header_get = {
            "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
            "accept-language": 'en-US,en;q=0.9',
            "cache-control": "max-age=0",
            "cookie": cookie,
            "dpr": "1",
            "priority": "u=0, i",
            "referer": "https://www.facebook.com/",
            "sec-ch-prefers-color-scheme": "dark",
            "sec-ch-ua": '"Google Chrome";v="137", "Chromium";v="137", "Not/A)Brand";v="24"',
            "sec-ch-ua-full-version-list": '"Google Chrome";v="137.0.7151.120", "Chromium";v="137.0.7151.120", "Not/A)Brand";v="24.0.0.0"',
            "sec-ch-ua-mobile": "?0",
            "sec-ch-ua-model": "",
            "sec-ch-ua-platform": "Windows",
            "sec-ch-ua-platform-version": "10.0.0",
            "sec-fetch-dest": "document",
            "sec-fetch-mode": "navigate",
            "sec-fetch-site": "none",
            "sec-fetch-user": "?1",
            "upgrade-insecure-requests": "1",
            "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                          "AppleWebKit/537.36 (KHTML, like Gecko) "
                          "Chrome/137.0.0.0 Safari/537.36"
        }
        self.header_post = {
            "accept": "*/*",
            "accept-language": 'en-US,en;q=0.9',
            "content-type": "application/x-www-form-urlencoded",
            "cookie": cookie,
            'Pragma': 'no-cache',
            "dpr": "1",
            "origin": "https://www.facebook.com",
            "priority": "u=0, i",
            "referer": "https://www.facebook.com/",
            "sec-ch-prefers-color-scheme": "dark",
            "sec-ch-ua": '"Google Chrome";v="137", "Chromium";v="137", "Not/A)Brand";v="24"',
            "sec-ch-ua-full-version-list": '"Google Chrome";v="137.0.7151.120", "Chromium";v="137.0.7151.120", "Not/A)Brand";v="24.0.0.0"',
            "sec-ch-ua-mobile": "?0",
            "sec-ch-ua-model": "",
            "sec-ch-ua-platform": "Windows",
            "sec-ch-ua-platform-version": "10.0.0",
            "sec-fetch-dest": "empty",
            "sec-fetch-mode": "cors",
            "sec-fetch-site": "same-origin",
            "upgrade-insecure-requests": "1",
            "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                          "AppleWebKit/537.36 (KHTML, like Gecko) "
                          "Chrome/137.0.0.0 Safari/537.36"
        }

    def up_load(self, post_id: str, image_path: str) -> Optional[str]:
        """Upload ảnh, trả về id_image."""
        id_fb = self.cookie.split('c_user=')[1].split(';')[0]

        if not os.path.isfile(image_path):
            print(f"Không tìm thấy file ảnh: {image_path}")
            return None

        try:
            fake_link = self.httpx.get(
                url=f'https://www.facebook.com/{post_id}',
                headers=self.header_get,
                timeout=150
            ).url
            form = self.httpx.get(
                url=f'{fake_link}',
                headers=self.header_get,
                timeout=150
            ).text
        except Exception as e:
            print(f"Lỗi khi tải trang Facebook (upload): {e}")
            return None

        try:
            fb_dtsg = form.split('"w":0,"f":"')[1].split('",')[0]
            jazoest = form.split('comet_req=15&jazoest=')[1].split('",')[0]
            lsd = form.split('["LSD",[],{"token":"')[1].split('"}')[0]
        except Exception as e:
            print(f"Lỗi lấy token upload ảnh: {e}")
            return None

        ext = os.path.splitext(image_path)[1].lower()
        if ext in ['.jfif', '.jpeg', '.jpg']:
            content_type = "image/jpeg"
        elif ext == '.png':
            content_type = "image/png"
        else:
            print(f"Unsupported image format: {ext}")
            return None

        try:
            with open(image_path, "rb") as f:
                files = {
                    "file": (os.path.basename(image_path), f, content_type)
                }
                headers_upload = {
                    'accept': '*/*',
                    "Accept-Encoding": "gzip",
                    'Accept-Language': 'en-US,en;q=0.9,vi;q=0.8',
                    'Cookie': self.cookie,
                    'Dpr': '1',
                    'Pragma': 'no-cache',
                    'Priority': 'u=0, i',
                    'referer': f'{fake_link}',
                    'Sec-CH-Prefers-Color-Scheme': 'dark',
                    'Sec-CH-UA': '"Google Chrome";v="135", "Not-A.Brand";v="8", "Chromium";v="135"',
                    'Sec-CH-UA-Full-Version-List': '"Google Chrome";v="135.0.7049.96", "Not-A.Brand";v="8.0.0.0", "Chromium";v="135.0.7049.96"',
                    'Sec-CH-UA-Mobile': '?0',
                    'Sec-CH-UA-Model': '""',
                    'Sec-CH-UA-Platform': '"Windows"',
                    'Sec-CH-UA-Platform-Version': '"10.0.0"',
                    'Sec-Fetch-Dest': 'document',
                    'Sec-Fetch-Mode': 'navigate',
                    'Sec-Fetch-Site': 'same-origin',
                    'Sec-Fetch-User': '?1',
                    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                                  'AppleWebKit/537.36 (KHTML, like Gecko) '
                                  'Chrome/135.0.0.0 Safari/537.36',
                    'X-Asbd-Id': '359341',
                    "X-Fb-Lsd": f"{lsd}",
                }

                # URL upload giữ nguyên như trong tool cũ
                url_upload = f"https://www.facebook.com/ajax/ufi/upload/?av={id_fb}&profile_id={id_fb}&source=19&target_id={id_fb}&__aaid=0&__user={id_fb}&__a=1&__req=17&__hs=20273.HYP%3Acomet_pkg.2.1...0&dpr=1&__ccg=EXCELLENT&__rev=1024455538&__s=2gcofg%3Azv0wa0%3At7n6nz&__hsi=7523196173020553131&__dyn=7xeUjGU5a5Q1ryaxG4Vp41twWwIxu13wFwhUngS3q2ibwNw9G2Saw8i2S1DwUx60GE5O0BU2_CxS320qa321Rwwwqo462mcwfG12wOx62G5Usw9m1YwBgK7o6C0Mo4G17yovwRwlE-U2exi4UaEW2G1jwUBwJK14xm3y11xfxmu3W3y261eBx_wHwoE2mwLyEbUGdG0HE88cA0z8c84q58jyUaUbGxe6Uak0zU8oC1hxB0qo4e4UO2m3Gfw-KufxamEbbxG1fBG2-2K2G1Rwgo620XEaUcEK&__csr=g5dd4T2y10ztOONIv2v4NAiyQKOTTsZsYBII8tNhiOtYlkQP4ZFEpey4jZcPXHATYkAGtj9UwLAROaACHAVdajujqACaZnAGihfF5iAp2AQiJoOHEzWGgCpeQQiQ9y4qmmmdBhqHBBVeQiFrKWU_B_x3iBy8CrFaXgoyuheiV99rALAy99VmnABG4_BAy42ifx6aKEV6AUjAwJx2Q4U-qFpUDxh7yoByGV8WczUNx69xicCAyUx3bx65UKQm5EKUC8wjopheaxCewzx28yF8C3qeyWwSyUSA11zoSbCyU8o9UC4ES747A9yo6q3-ijxeu7UrUCt1a58pJaawEx2ewTKmez888oG3im0mCl123e3zbqFki0DWwxwDw4Og2kg2Wz4dxq6o3Ea0lJk0NVo30wLwh815oowc20hWrg3JwywbZwk82sw5xo1dk0wk4o8o95DyQdy40yWgcU2oG645pt0trx65oKiESdxe1Xwh8O9fyA0AHw4pw6Nw1vyU0bue07ko4C1JCw17u0FU0Ne00ROoiy8B2Uy320pu3Si0k-E1q8S0wo2Sw3hE080o5G362G1Cw8Gawcy0bTw0VVG583Mg21wIzUux0w8o0hqwhU4C1pg1vrxS0U40eYwKwHgK9gnxe0dJG545-09Lwba0VA038q0Dz02c87O0hC1Wwda08gyU0VUw0R69wahOkye0n65o0Km2W4A&__hsdp=gbA6uw8i0PPE98y2qEO48VfmvlEsAhiCir9QN9cB58912wk4j8qy6tA49KbHnC8giZkzWShu45LByJASPEQiDlc_4MGN28mzFN4rYbkBej0S4130wgjYuwHaOI9EIaF4lJD8l4gFFaRdLP9cGlEt8VlKqkwAJum8gogvgOEF9aow-G_m8jhuUgzUE-icL8v8FApLbBRgKmnLKbKiJi6rSkgl9mz11amiAznmyd2b494HghjgyC98h342FWAzoPgGBO7B253k4F8xLPQkC4Uqp4xgC6C9Uy8pcFkAkAq6A2S9Qm9gV0Hwxg8okxS8Azox9ybml4WFc40Kyi2UEE98gBUWuqmVbJyJ52yByah44awwwFxanqo8UiyV8bQ24FoQF418pbckUij3gQCbxORDacwSG22bp5xbgayDwnUswRuu3OegR0mQq2i1Owgk3m0D8bobU9axW5Uesd0XwgA2a5EcE4HwIg6mcxSQ3Neexoc0xxJ1Ewyljovz49h8Hw4DwmUaoc84afwJzo-322em1rwnU423m1bwKwno2szQ1rG1ca1og6q1Twa23J0xw8y322y0CEuwuE2Bwoo3Ew5ow53wd-78y1ewdUEeEc87K2u0om0G8fU6y0yUkwn8uwlU6aq0I819U8ovw9im0lG4o2PDwj86u0bmwbmU7u0EUsxe09OwxwjU6a1xwoo2xw41w9O0hS1bw2KQ&__hblp=09Bzk1kkR2km4oV1G22VUdUdE6y2W26322u4EgwBwaa2a0hqGU727V8c85Cq1hK1iws8oxCq4U8pUK8wUgKcyUjG7U8U8U5i1Dzoa84i2y1cm2C4ESVK1FwOwyw-wBwYx6E2ExWi1Pg7t0XKq5odUqG22cBm4E2mx-3vFk1czE1fUdo6i3u3S14wUg563W1Cxq2G1ixi1Og9Ujw9q2u2ZaEb81ho12EeE-1kBwpU5e3yu0wpo26wb61nG11wpQ0O8lwdPwwxG0DEa9U26yUuwCz89UuwLwto888ojyElw-wuEowjE12o1Io762m0_E6S321XwDwei9wvqgkgiG361vxGexm1Egd8lw_xi1sxW1nxe1eCwno5a0iuUtx-0B9obE3owQxS4rwaOFWxiawFwpU0Am1Wxm0Jry9VpU98cUeo6C78jwo81ZUpwEwi86a1oy8520qi1lwQwxwgo5-awp9XxGdwywgoG10wu862m0KF82dgsEE&__sjsp=gbA6uw8i0PPE848wCGcx3crmvlEsAhiCJIzAppyakwA4a1gh4oAxRpkAiibHny4hJ4XFaWy45VpolhyczzZc_fPCbAamEAxfiAgOnAgN9qDJpvACJyem1xzo4phPGEuF6xlKXauye5ScgKbIEGqlAwymaB89bAzA3B3UV38iAUWQ78qfxn8vgJ6XODHgK4ohKvl0BjG7oR8R9p9oiihaQ4ki8Kapkcgb988kdH8uk8kdgny66U3iwTQ0ji39wRBUWexah2J5b7a4F44U6lwc10tQMQd80_2DwnU5W0V87a0ke2-16wkv201rA1BwrrzEm306J0hEHw63wmE0Wafg2Ha0tC0d-w18a1nwdUE054i0Eo&__comet_req=15&fb_dtsg={fb_dtsg}&jazoest={jazoest}&lsd={lsd}&__spin_r=1024455538&__spin_b=trunk&__spin_t=1751630607&__crn=comet.fbweb.CometSinglePostDialogRoute"

                response = self.httpx.post(
                    url_upload,
                    headers=headers_upload,
                    files=files,
                    timeout=150
                )
                resp_text = clean_fb_response(response.text)
                if 'fbid":"' in resp_text:
                    id_image = resp_text.split('"fbid":"')[1].split('","')[0]
                    print("ID ảnh:", id_image)
                    return id_image
                else:
                    print("Không tìm thấy id ảnh trong response")
                    return None
        except Exception as e:
            print(f"Lỗi khi upload ảnh: {e}")
            return None

    def auto_comment_image(self, post_id: str, text: str, id_image: str) -> Optional[str]:
        """Comment kèm ảnh, trả về link comment (nếu parse được)."""
        id_fb = self.cookie.split('c_user=')[1].split(';')[0]
        try:
            fake_link = self.httpx.get(
                url=f'https://www.facebook.com/{post_id}',
                headers=self.header_get,
                timeout=15
            ).url
            form = self.httpx.get(
                url=f'{fake_link}',
                headers=self.header_get,
                timeout=15
            ).text
        except Exception as e:
            print(f"Lỗi network khi lấy dữ liệu comment image: {e}")
            return None

        try:
            fb_dtsg = form.split('"w":0,"f":"')[1].split('",')[0]
            jazoest = form.split('comet_req=15&jazoest=')[1].split('",')[0]
            lsd = form.split('["LSD",[],{"token":"')[1].split('"}')[0]
        except Exception as e:
            print(f"Lỗi lấy token comment ảnh: {e}")
            return None

        # feedback_id
        feedback = None
        m = re.search(r'"feedback":{"id":"(.*?)"', form)
        if m:
            feedback = m.group(1)
        else:
            if "_" in post_id:
                feedback = post_id.split("_", 1)[1]
                print(f"Không thấy 'feedback', dùng fallback feedback_id={feedback}")
            else:
                print("Không lấy được feedback id.")
                return None

        data = {
            "av": f"{id_fb}",
            "__user": f"{id_fb}",
            "fb_dtsg": f"{fb_dtsg}",
            "jazoest": f"{jazoest}",
            "lsd": f"{lsd}",
            "doc_id": "9761804193899543",
            "fb_api_caller_class": "RelayModern",
            "fb_api_req_friendly_name": "useCometUFICreateCommentMutation",
            '__dyn': '',
            "variables": json.dumps({
                "feedLocation": "NEWSFEED",
                "feedbackSource": 1,
                "groupID": None,
                "input": {
                    "feedback_id": f"{feedback}",
                    "feedback_source": "TAHOE",
                    "is_tracking_encrypted": True,
                    "tracking": [],
                    "actor_id": f"{id_fb}",
                    "client_mutation_id": "1",
                    "message": {"ranges": [], "text": f"{text}"},
                    "attachments": [{"media": {"id": f"{id_image}"}}],
                },
                "useDefaultActor": False,
                "__relay_internal__pv__CometUFIReactionsEnableShortNamerelayprovider": False
            }),
            "server_timestamps": True
        }

        try:
            response = self.httpx.post(
                url="https://www.facebook.com/api/graphql/",
                headers=self.header_post,
                data=data,
                timeout=30
            )
            resp_text = response.text
        except Exception as e:
            print(f"Lỗi network khi gửi comment ảnh: {e}")
            return None

        try:
            content = resp_text
            id_base64 = content.split('"comment":{"id":"')[1].split('","')[0]
            decoded_bytes = base64.b64decode(id_base64)
            id_v1 = decoded_bytes.decode('utf-8')
            id_comment = id_v1.split('comment:')[1]
            url_comment = content.split('"url":"')[3].split('"},"')[0]

            print("Comment ID:", id_comment)
            print("URL comment:", url_comment)
            with open('link.txt', 'a', encoding='utf-8') as f:
                f.write(f'{id_comment}|{url_comment}\n')
            return url_comment
        except Exception:
            print("Không parse được comment_id / url từ response.")
            return None


# =============== TẠO GROUP ===============

def create_group_and_get_id(cookie: str, name: str, privacy: str) -> Optional[str]:
    user_id = get_user_id_from_cookie(cookie)
    fb_dtsg, lsd, jazoest = get_tokens_from_groups_create(cookie)

    url = 'https://www.facebook.com/api/graphql/'

    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                      'AppleWebKit/537.36 (KHTML, like Gecko) '
                      'Chrome/143.0.0.0 Safari/537.36 Edg/143.0.0.0',
        'Content-Type': 'application/x-www-form-urlencoded',
        'sec-ch-ua-full-version-list': '"Microsoft Edge";v="143.0.3650.75", "Chromium";v="143.0.7499.41", "Not A(Brand";v="24.0.0.0"',
        'sec-ch-ua-platform': '"Windows"',
        'sec-ch-ua': '"Microsoft Edge";v="143", "Chromium";v="143", "Not A(Brand";v="24"',
        'x-fb-friendly-name': 'useGroupsCometCreateMutation',
        'sec-ch-ua-mobile': '?0',
        'sec-ch-ua-model': '""',
        'x-asbd-id': '359341',
        'x-fb-lsd': lsd,
        'sec-ch-prefers-color-scheme': 'dark',
        'sec-ch-ua-platform-version': '"15.0.0"',
        'origin': 'https://www.facebook.com',
        'sec-fetch-site': 'same-origin',
        'sec-fetch-mode': 'cors',
        'sec-fetch-dest': 'empty',
        'referer': 'https://www.facebook.com/groups/create/',
        'accept-language': 'vi,en;q=0.9',
        'priority': 'u=1, i',
        'Cookie': cookie
    }

    variables = {
        "input": {
            "attribution_id_v2": "GroupsCometCreateRoot.react,comet.group.create,unexpected,1765478829805,231058,,,;GroupsCometCrossGroupFeedRoot.react,comet.groups.feed,via_cold_start,1765478828484,697432,2361831622,,",
            "bulk_invitee_members": [],
            "cover_focus": None,
            "discoverability": "ANYONE",
            "enable_contextual_actors": False,
            "is_forum": False,
            "is_purchaser_automatic_membership_approval_enabled": False,
            "members": [],
            "name": name,
            "privacy": privacy,
            "referrer": "LHC_COMET_GROUPS_HOME",
            "set_affiliation": False,
            "should_invite_followers": False,
            "actor_id": user_id,
            "client_mutation_id": "1"
        },
        "scale": 1
    }

    # Data clone theo request create group của bạn (giữ nguyên các field khác)
    data = {
        'av': user_id,
        '__aaid': '0',
        '__user': user_id,
        '__a': '1',
        '__req': '16',
        '__hs': '20433.HCSV2:comet_pkg.2.1...0',
        'dpr': '1',
        '__ccg': 'GOOD',
        '__rev': '1030952664',
        '__s': 'xrnh1d:rpyry0:nbwq5v',
        '__hsi': '7582673837098390152',
        '__dyn': '7xeUjGU5a5Q1ryaxG4Vp41twWwIxu13wFwhUKbgS3q2ibwNw9G2Saw8i2S1DwUx60GE3Qwb-q7oc81EEc87m221Fwgo9oO0-E4a3a4oaEnxO0Bo7O2l2Utwqo5W1ywiE4u9x-3m1mzXw8W58jwGzEaE5e3ym2SU4i5oe8cEW4-5pUfEe88o4Wm7-2K1yw9q2-awLyESE7i3C223908O3216xi4UK2K2WEjxK2B08-269wkopg6C13xecwBwWzUlwEKufxamEbbxG1fBG2-2K0E8461wweW2K3abxG6E2Uw',
        '__csr': 'ga46Bf246YAJFl1fn5JN75l6n24OFqOcBfEy5Pb_-zjPNkmDb4ntAWvV2lisZFThjfriRrZ9niEKlaAExaKFbBWKimWWFGRDFSnnBrF5jULKO7QmCmtuEyF9uQSZVURmc8bx6RV8xd6Feh925XHHUVeE-HyFoGES8y9WBDy8BkdDCDy98yrCBKEOq9yoS5V9Qcx2qi6AbASqdgzByaXV8ixiu4ueyE8USbxu2u6Hg8ooDyoOUKbKfgyewIzUyjUiUlyk9wzwjozgarxGam6EhwlobUS58kyUKifCxe11x-m78-4Elxa9zEoxa2i78x1ebAx2q2u4GwjEgwlE4G6XU9ooBwjUf47GwDwi8O16w8eEbo9UswkU4-exy3q0DU1bo6S2y2HzUS0qHwso3s8q1aU3Nxe0AEyewUweF0dO2S07-Gjw0UVxu024J02gE0s1w19q00NdU15U2Gz9Q0ga9g0I928C0IU19EB38x01c8w8m0qy11w3so0gcz8C3-8UOtwoU0grw3lo0muw2KU0EW2y08Vw0LbC89wbqU2kg0WF05PwgUQM0dZE0Te1zo1sU0unyE3MCwvm1bwc-0oO',
        '__hsdp': '',
        '__hblp': '',
        '__sjsp': '',
        '__comet_req': '15',
        'fb_dtsg': fb_dtsg,
        'jazoest': jazoest,
        'lsd': lsd,
        '__spin_r': '1030952664',
        '__spin_b': 'trunk',
        '__spin_t': '1765478830',
        '__crn': 'comet.fbweb.GroupsCometCreateRoute',
        'qpl_active_flow_ids': '431630887',
        'fb_api_caller_class': 'RelayModern',
        'fb_api_req_friendly_name': 'useGroupsCometCreateMutation',
        'server_timestamps': 'true',
        'variables': json.dumps(variables, ensure_ascii=False),
        'scale': '1',
        'doc_id': '32796728273304624',
        'fb_api_analytics_tags': '["qpl_active_flow_ids=431630887"]'
    }

    resp = requests.post(url, headers=headers, data=data)
    print(f"[CREATE GROUP] Status Code: {resp.status_code}")

    with open("response_create_group_fb.json", "w", encoding="utf-8") as f:
        f.write(resp.text)

    group_id = extract_group_id_from_response(resp.text)
    if group_id:
        print(f"[+] Tạo group OK, group_id = {group_id}")
    else:
        print("❌ Không lấy được group_id từ response, xem response_create_group_fb.json để debug.")
    return group_id


# =============== ĐĂNG BÀI LÊN GROUP ===============

def build_post_variables(user_id: str, group_id: str, message_text: str) -> dict:
    """
    Variables cho ComposerStoryCreateMutation (đăng bài vào group).
    """
    return {
        "input": {
            "composer_entry_point": "inline_composer",
            "composer_source_surface": "group",
            "composer_type": "group",
            "logging": {
                "composer_session_id": "59968af5-b70d-45a0-b6cf-06d119f32871"
            },
            "source": "WWW",
            "message": {
                "ranges": [],
                "text": message_text
            },
            "with_tags_ids": None,
            "inline_activities": [],
            "text_format_preset_id": "0",
            "group_flair": {
                "flair_id": None
            },
            "composed_text": {
                "block_data": ["{}"],
                "block_depths": [0],
                "block_types": [0],
                "blocks": [message_text],
                "entities": ["[]"],
                "entity_map": "{}",
                "inline_styles": ["[]"]
            },
            "navigation_data": {
                "attribution_id_v2": "CometGroupDiscussionRoot.react,comet.group,unexpected,1768218473650,30632,2361831622,,;GroupsCometCrossGroupFeedRoot.react,comet.groups.feed,mega_menu,1768218472251,246082,2361831622,,"
            },
            "tracking": [None],
            "event_share_metadata": {
                "surface": "newsfeed"
            },
            "audience": {
                "to_id": group_id
            },
            "actor_id": user_id,
            "client_mutation_id": "1"
        },
        "feedLocation": "GROUP",
        "feedbackSource": 0,
        "focusCommentID": None,
        "gridMediaWidth": None,
        "groupID": None,
        "scale": 1,
        "privacySelectorRenderLocation": "COMET_STREAM",
        "renderLocation": "group",
        "useDefaultActor": False,
        "inviteShortLinkKey": None,
        "isFeed": False,
        "isFundraiser": False,
        "isFunFactPost": False,
        "isGroup": True,
        "isEvent": False,
        "isTimeline": False,
        "isSocialLearning": False,
        "isPageNewsFeed": False,
        "isProfileReviews": False,
        "isWorkSharedDraft": False,
        "hashtag": None,
        "canUserManageOffers": False
    }


def post_to_group_and_get_post_id(cookie: str, group_id: str, message_text: str) -> Optional[str]:
    user_id = get_user_id_from_cookie(cookie)
    fb_dtsg, lsd, jazoest = get_tokens_from_groups_create(cookie)
    variables = build_post_variables(user_id, group_id, message_text)

    url = "https://www.facebook.com/api/graphql/"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                      "AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/143.0.0.0 Safari/537.36",
        "Accept": "*/*",
        "Accept-Language": "vi,en;q=0.9",
        "Content-Type": "application/x-www-form-urlencoded",
        "Origin": "https://www.facebook.com",
        "Referer": f"https://www.facebook.com/groups/{group_id}",
        "Sec-Fetch-Site": "same-origin",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Dest": "empty",
        "sec-ch-prefers-color-scheme": "dark",
        "sec-ch-ua": '"Google Chrome";v="143", "Chromium";v="143", "Not A(Brand";v="24"',
        "sec-ch-ua-full-version-list": '"Google Chrome";v="143.0.7499.193", "Chromium";v="143.0.7499.193", "Not A(Brand";v="24.0.0.0"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
        "sec-ch-ua-platform-version": '"19.0.0"',
        "Cookie": cookie,
        "x-asbd-id": "359341",
        "x-fb-friendly-name": "ComposerStoryCreateMutation",
        "x-fb-lsd": lsd,
    }

    data = {
        "av": user_id,
        "__aaid": "0",
        "__user": user_id,
        "__a": "1",
        "fb_dtsg": fb_dtsg,
        "jazoest": jazoest,
        "lsd": lsd,
        "fb_api_caller_class": "RelayModern",
        "fb_api_req_friendly_name": "ComposerStoryCreateMutation",
        "server_timestamps": "true",
        "variables": json.dumps(variables, ensure_ascii=False),
        "doc_id": "25603971275935986",
    }

    resp = requests.post(url, headers=headers, data=data)
    print(f"[POST] Status Code: {resp.status_code}")

    with open("response_post_group.json", "w", encoding="utf-8") as f:
        f.write(resp.text)

    post_id = extract_post_id_from_response(resp.text)
    if post_id:
        print(f"[+] Đăng bài OK, post_id = {post_id}")
    else:
        print("❌ Không lấy được post_id từ response, xem response_post_group.json để debug.")

    return post_id


# =============== MAIN: TẠO GROUP -> POST -> COMMENT ===============

if __name__ == "__main__":
    if "c_user=" not in COOKIE:
        print("❌ Bạn chưa điền COOKIE (c_user).")
        sys.exit(0)

    # 1) Tạo group mới
    new_group_id = create_group_and_get_id(COOKIE, GROUP_NAME, GROUP_PRIVACY)
    if not new_group_id:
        sys.exit(0)

    # Đợi 2s cho FB sync group
    time.sleep(2)

    # 2) Đăng bài vào group mới
    new_post_id = post_to_group_and_get_post_id(COOKIE, new_group_id, POST_TEXT)
    if not new_post_id:
        sys.exit(0)

    fb = requests_fb(COOKIE)

    # 3) Loop 15 lần comment ảnh vào bài vừa đăng
    for i in range(1, 41):
        print(f"\n===== COMMENT LẦN {i}/15 =====")

        # --- TẠO ĐUÔI RANDOM 20–40 KÝ TỰ VÀ ĐỔI STYLE ---
        rand_len = random.randint(20, 40)
        raw_tail = ''.join(random.choice(BASE) for _ in range(rand_len))
        styled_tail = multi_style_per_char(raw_tail)

        # Văn bản cố định + đuôi style
        comment_text = f"{COMMENT_TEXT} {styled_tail}"
        print("Nội dung comment:", comment_text)

        # --- ẢNH NGẪU NHIÊN ---
        img_path = get_random_image_from_folder(IMG_DIR)
        if not img_path:
            print("❌ Không có ảnh để comment, dừng.")
            break

        id_img = fb.up_load(new_post_id, img_path)
        if not id_img:
            print("❌ Upload ảnh thất bại, bỏ qua lần này.")
            continue

        link_cmt = fb.auto_comment_image(new_post_id, comment_text, id_img)
        if link_cmt:
            print(f"✅ Comment {i} OK: {link_cmt}")
        else:
            print(f"⚠️ Comment {i} gửi nhưng không parse được link (kiểm tra trên FB).")

        time.sleep(0.5)

    print("\n🎯 XONG: Tạo group -> đăng bài -> 15 comment.")
