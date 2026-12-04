import requests
import time
import random
import uuid
try:
    from core import pyotp
except ImportError:
    import pyotp
import string
import json
import sys
import httpx
import base64

# Color codes for terminal output
vang = "\033[1;33m"
red = "\033[1;31m"
luc = "\033[1;32m"


# -------------------- Functions from first script --------------------
def unlockforaccout(i):
    try:
        tam = i.split('|')
        cookie = ''
        for j in tam:
            if 'datr' in j and 'c_user' in j:
                cookie = j.strip()
                break
        if cookie == '':
            luuloick(i)
        vitridatr = cookie.find('datr')
        if vitridatr <= 5:
            pass
        else:
            try:
                ttdatr = cookie.split('datr')[1].strip()
                checker = ttdatr.count(';')
                if int(checker) == 1:
                    ttdatr = 'datr' + ttdatr
                    cookie = cookie.replace(ttdatr, '')
                    cookie = ttdatr + cookie
                elif int(checker) == 0:
                    ttdatr = 'datr' + ttdatr
                    cookie = cookie.replace(ttdatr, '')
                    cookie = ttdatr + '; ' + cookie
                else:
                    ttdatr = ttdatr.split(';')[0]
                    ttdatr = 'datr' + ttdatr + ';'
                    cookie = cookie.replace(ttdatr, '')
                    cookie = ttdatr + cookie
            except:
                luuloick(i)
    except:
        luuloick(i)
    headers = {
        'User-Agent': 'Mozilla/5.0 (Linux; Android 15; RMX5020 Build/AP3A.240617.008) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/139.0.7258.143 Mobile Safari/537.36',
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7',
        'Content-Type': 'application/x-www-form-urlencoded',
        'cache-control': 'max-age=0',
        'dpr': '2',
        'viewport-width': '980',
        'sec-ch-ua': '"Not;A=Brand";v="99", "Android WebView";v="139", "Chromium";v="139"',
        'sec-ch-ua-mobile': '?1',
        'sec-ch-ua-platform': '"Android"',
        'sec-ch-ua-platform-version': '""',
        'sec-ch-ua-model': '""',
        'sec-ch-prefers-color-scheme': 'dark',
        'origin': 'https://m.facebook.com',
        'upgrade-insecure-requests': '1',
        'x-requested-with': 'mark.via.gp',
        'sec-fetch-site': 'same-origin',
        'sec-fetch-mode': 'navigate',
        'sec-fetch-user': '?1',
        'sec-fetch-dest': 'document',
        'referer': 'https://m.facebook.com/checkpoint/601051028565049/?next=https%3A%2F%2Fm.facebook.com%2Flogin%2Fsave-device%2F&wtsid=rdr_0Kkk3vhld31Rq9xPs&_rdr',
        'accept-language': 'vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7',
        'priority': 'u=0, i',
    }
    dt = requests.get('https://www.facebook.com/', headers=headers, cookies={'cookie': cookie}).text
    if 'checkpoint/1501092823525282' in dt:
        return 2
    try:
        fb_dtsg = dt.split('name="fb_dtsg" value="')[1].split('"')[0]
        jazoest = dt.split('name="jazoest" value="')[1].split('"')[0]
    except:
        return 1
    data = {
        'jazoest': jazoest,
        'fb_dtsg': fb_dtsg,
    }
    time.sleep(5)
    response = requests.post(f'https://m.facebook.com/checkpoint/601051028565049/submit/',
                             cookies={'cookie': cookie}, headers=headers, data=data).text


class FacebookLogin:
    def __init__(self, uid_phone_mail="", password="", twwwoo2fa=""):
        self.uid_phone_mail = uid_phone_mail
        self.password = password
        self.twwwoo2fa = twwwoo2fa
        self.url = "https://b-graph.facebook.com/auth/login"
        self.headers = {
            "content-type": "application/x-www-form-urlencoded",
            "x-fb-request-analytics-tags": '{"network_tags":{"product":"350685531728","retry_attempt":"0"},"application_tags":"unknown"}',
            "x-fb-net-hni": "45201",
            "zero-rated": "0",
            "x-fb-sim-hni": "45201",
            "x-fb-connection-quality": "EXCELLENT",
            "x-fb-friendly-name": "authenticate",
            "x-fb-connection-bandwidth": "78032897",
            "x-tigon-is-retry": "False",
            "user-agent": "Dalvik/2.1.0 (Linux; U; Android 9; 23113RKC6C Build/PQ3A.190705.08211809) [FBAN/FB4A;FBAV/417.0.0.33.65;FBPN/com.facebook.katana;FBLC/vi_VN;FBBV/480086274;FBCR/MobiFone;FBMF/Redmi;FBBD/Redmi;FBDV/23113RKC6C;FBSV/9;FBCA/x86:armeabi-v7a;FBDM/{density=1.5,width=1280,height=720};FB_FW/1;FBRV/0;]",
            "authorization": "OAuth null",
            "x-fb-connection-type": "WIFI",
            "x-fb-device-group": "3342",
            "priority": "u=3,i",
            "x-fb-http-engine": "Liger",
            "x-fb-client-ip": "True",
            "x-fb-server-cluster": "True"
        }
        self.data = {
            "adid": "a63f3e1b-4446-40dd-be8f-9a01e5207062",
            "format": "json",
            "device_id": "",
            "email": self.uid_phone_mail,
            "password": self.password,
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
            "account_switcher_uids": '["' + self.uid_phone_mail + '"]',
            "fb4a_shared_phone_cpl_experiment": "fb4a_shared_phone_nonce_cpl_at_risk_v3",
            "fb4a_shared_phone_cpl_group": "enable_v3_at_risk",
            "enroll_misauth": "false",
            "generate_session_cookies": "1",
            "error_detail_type": "button_with_disabled",
            "source": "login",
            "machine_id": "",
            "jazoest": "22610",
            "meta_inf_fbmeta": "V2_UNTAGGED",
            "advertiser_id": "a63f3e1b-4446-40dd-be8f-9a01e5207062",
            "encrypted_msisdn": "",
            "currently_logged_in_userid": "0",
            "locale": "vi_VN",
            "client_country_code": "VN",
            "fb_api_req_friendly_name": "authenticate",
            "fb_api_caller_class": "Fb4aAuthHandler",
            "api_key": "",
            "sig": "214049b9f17c38bd767de53752b53946",
            "access_token": ""
        }
        self.session = requests.Session()

    def login(self):
        response = self.session.post(self.url, headers=self.headers, data=self.data)
        response_json = response.json()

        try:
            twofactor_code = pyotp.TOTP(self.twwwoo2fa).now()
            response_2 = requests.post('https://b-graph.facebook.com/auth/login', data={
                'locale': 'vi_VN',
                'format': 'json',
                'email': self.uid_phone_mail,
                'device_id': str(uuid.uuid4()),
                'access_token': "",
                'generate_session_cookies': 'true',
                'generate_machine_id': '1',
                'twofactor_code': twofactor_code,
                'credentials_type': 'two_factor',
                'error_detail_type': 'button_with_disabled',
                'first_factor': response_json['error']['error_data']['login_first_factor'],
                'password': self.password,
                'userid': response_json['error']['error_data']['uid'],
                'machine_id': response_json['error']['error_data']['login_first_factor']
            }, headers=self.headers)

            try:
                response_2_json = response_2.json()
                if 'access_token' in response_2_json:
                    print("\n=== TOKEN ===")
                    print(f"access_token={response_2_json['access_token']}")

                if 'session_cookies' in response_2_json:
                    print("\n=== COOKIES ===")
                    cookies_string = ""
                    for cookie in response_2_json['session_cookies']:
                        cookies_string += f"{cookie['name']}={cookie['value']}; "
                return [response_2_json['access_token'], cookies_string.rstrip('; ')]

            except (json.JSONDecodeError, KeyError):
                return []

        except json.JSONDecodeError:
            print("Response không phải là JSON hợp lệ:", response_2.text)
            return []
        except requests.RequestException as e:
            print("Lỗi khi gửi request:", str(e))
            return []
        except KeyError as e:
            print("Lỗi truy cập dữ liệu JSON:", str(e))
            return []
        except Exception as e:
            print("Lỗi không xác định:", str(e))
            return []


def unlock(cookie, i):
    headers = {
        'User-Agent': 'Mozilla/5.0 (Linux; Android 15; RMX5020 Build/AP3A.240617.008) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/139.0.7258.143 Mobile Safari/537.36',
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7',
        'Content-Type': 'application/x-www-form-urlencoded',
        'cache-control': 'max-age=0',
        'dpr': '2',
        'viewport-width': '980',
        'sec-ch-ua': '"Not;A=Brand";v="99", "Android WebView";v="139", "Chromium";v="139"',
        'sec-ch-ua-mobile': '?1',
        'sec-ch-ua-platform': '"Android"',
        'sec-ch-ua-platform-version': '""',
        'sec-ch-ua-model': '""',
        'sec-ch-prefers-color-scheme': 'dark',
        'origin': 'https://m.facebook.com',
        'upgrade-insecure-requests': '1',
        'x-requested-with': 'mark.via.gp',
        'sec-fetch-site': 'same-origin',
        'sec-fetch-mode': 'navigate',
        'sec-fetch-user': '?1',
        'sec-fetch-dest': 'document',
        'referer': 'https://m.facebook.com/checkpoint/601051028565049/?next=https%3A%2F%2Fm.facebook.com%2Flogin%2Fsave-device%2F&wtsid=rdr_0Kkk3vhld31Rq9xPs&_rdr',
        'accept-language': 'vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7',
        'priority': 'u=0, i',
    }
    dt = requests.get('https://www.facebook.com/', headers=headers, cookies={'cookie': cookie}).text
    if 'Facebook - Đăng nhập' in dt:
        print('vaof')
        try:
            tt = i.split('|')
            uid_phone_mail = tt[0].strip()
            password = tt[1].strip()
            twwwoo2fa = ''
            for k in tt:
                if len(k.strip()) == 32:
                    twwwoo2fa = k.replace(" ", "")
                    break
            if twwwoo2fa == '':
                return 4
            fb_login = FacebookLogin(uid_phone_mail, password, twwwoo2fa)
            status1 = fb_login.login()
            if status1:
                cuoicung = f"{uid_phone_mail}|{password}|{twwwoo2fa}|{status1[0]}|{status1[1]}"
                unlockforaccout(cuoicung)
                accout(cuoicung)
                return 0
            else:
                return 5
        except:
            return 3
    if 'checkpoint/1501092823525282' in dt:
        return 2
    try:
        fb_dtsg = dt.split('name="fb_dtsg" value="')[1].split('"')[0]
        jazoest = dt.split('name="jazoest" value="')[1].split('"')[0]
    except:
        return 1
    data = {
        'jazoest': jazoest,
        'fb_dtsg': fb_dtsg,
    }
    time.sleep(5)
    print('voo unlock')
    response = requests.post(f'https://m.facebook.com/checkpoint/601051028565049/submit/',
                             cookies={'cookie': cookie}, headers=headers, data=data).text
    return 1


def luu(dulieu):
    open('loc.txt', "a", encoding='utf-8').write(dulieu + '\n')


def accout(dulieu):
    open('accout.txt', "a", encoding='utf-8').write(dulieu + '\n')


def luuloick(dulieu):
    open('loikhongcocookie.txt', "a", encoding='utf-8').write(dulieu + '\n')


def checkpoint(dulieu):
    open('checkpoint.txt', "a", encoding='utf-8').write(dulieu + '\n')


def saipass(dulieu):
    open('saipass.txt', "a", encoding='utf-8').write(dulieu + '\n')


def no2fa(dulieu):
    open('no2fa.txt', "a", encoding='utf-8').write(dulieu + '\n')


# Hàm chính để chạy với cookie được truyền vào
def run_with_cookie(cookie):
    # Xử lý cookie
    if cookie == '':
        print('Chưa nhập cookie!')
        return
    i = cookie
    try:
        tam = i.split('|')
        cookie = ''
        for j in tam:
            if 'datr' in j and 'c_user' in j:
                cookie = j.strip()
                break
        if cookie == '':
            luuloick(i)

        vitridatr = cookie.find('datr')
        if vitridatr <= 5:
            pass
        else:
            try:
                ttdatr = cookie.split('datr')[1].strip()
                checker = ttdatr.count(';')
                if int(checker) == 1:
                    ttdatr = 'datr' + ttdatr
                    cookie = cookie.replace(ttdatr, '')
                    cookie = ttdatr + cookie
                elif int(checker) == 0:
                    ttdatr = 'datr' + ttdatr
                    cookie = cookie.replace(ttdatr, '')
                    cookie = ttdatr + '; ' + cookie
                else:
                    ttdatr = ttdatr.split(';')[0]
                    ttdatr = 'datr' + ttdatr + ';'
                    cookie = cookie.replace(ttdatr, '')
                    cookie = ttdatr + cookie
            except:
                luuloick(i)
    except:
        luuloick(i)

    try:
        kiemtra = unlock(cookie, i)
        if kiemtra == 0:
            print(f'{luc}Acc out : ' + i)
        elif kiemtra == 1:
            luu(i)
            print(f'{vang}Ok : ' + i)
        elif kiemtra == 2:
            checkpoint(i)
            print(f'{red}Checkpoint : ' + i)
        elif kiemtra == 3:
            luuloick(i)
            print(f'{red}Looix login acc : ' + i)
        elif kiemtra == 4:
            no2fa(i)
            print(f'{red}acc no2fa : ' + i)
        elif kiemtra == 5:
            saipass(i)
            print(f'{red}acc sai pass : ' + i)
    except Exception as e:
        print(f"{red}lỗi khoong xacs dinh : " + i)
        luuloick(i)
        print(e)

    # Chạy phần REQUESTS_FACEBOOK với cùng cookie
    cookie2 = cookie.replace(' ', '')
    fb = REQUESTS_FACEBOOK(cookie2)
    fb.allow()


# -------------------- Main execution --------------------
if __name__ == "__main__":
    # Khai báo cookie tại đây
    cookie = ""
    run_with_cookie(cookie)


# -------------------- Class REQUESTS_FACEBOOK --------------------
class REQUESTS_FACEBOOK:
    def __init__(self, Cookie):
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

        self.check_account()

    def check_account(self):
        url = self.api.get(url=f'https://www.facebook.com/', timeout=30).url
        html = self.api.get(url=url, timeout=30).text

        self.fb_dtsg = html.split(r'''["DTSGInitialData",[],{"token":"''')[1].split(r'''"},''')[0]
        print(f'Lấy thành công token fb_dtsg:{self.fb_dtsg}')
        self.jazoest = html.split(r'''&jazoest=''')[1].split(r'''",''')[0]
        print(f'Lấy thành công token jazoest:{self.jazoest}')
        self.LSD = html.split(r'''["LSD",[],{"token":"''')[1].split(r'''"},''')[0]
        print(f'Lấy thành công token LSD:{self.LSD}')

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
            'variables': r'''{"input":{"client_mutation_id":"2","actor_id":"%s","device_id":null,"experience_id":"%s","extra_params_json":"{\"__aectx__\":\"{\\\"id\\\":\\\"%s\\\",\\\"flows\\\":[{\\\"id\\\":\\\"user_cookie_choice_v2\\\",\\\"prompts\\\":[{\\\"id\\\":\\\"user_cookie_choice_granular_control\\\"}]}]}\"}","flow":"USER_COOKIE_CHOICE_V2","inputs_json":"{\"other_company_trackers_on_foa\":\"\",\"advertising\":\"\",\"analytics\":\"\",\"content_and_media\":\"\",\"productivity\":\"\",\"fb_trackers_on_other_companies\":\"\",\"ADOBE_MARKETO\":\"\",\"GOOGLE_ADS\":\"\",\"KOCHAVA\":\"\",\"LINKEDIN_MARKETING\":\"\",\"SALESFORCE_MARKETING\":\"\",\"X_ADS\":\"\",\"GOOGLE_ANALYTICS\":\"\",\"MEDALLIA\":\"\",\"AMAZON_AWS_CONTENT\":\"\",\"BRIGHTEDGE\":\"\",\"CLOUDFRONT\":\"\",\"GIPHY\":\"\",\"GOOGLE_MEDIA\":\"\",\"NEW_YORK_TIMES\":\"\",\"SOUNDCLOUD\":\"\",\"SPOTIFY\":\"\",\"SPREAKER\":\"\",\"TED\":\"\",\"TENOR\":\"\",\"TIKTOK\":\"\",\"VIMEO\":\"\",\"X\":\"\",\"YOUTUBE\":\"\",\"APPLE_PAY\":\"\",\"CHILI_PIPER\":\"\",\"GOOGLE\":\"\",\"JIO\":\"\",\"MAPBOX\":\"\",\"card_index_0_learnt_more\":\"\",\"card_index_1_learnt_more\":\"\",\"card_index_2_learnt_more\":\"\",\"card_index_3_learnt_more\":\"\"}","outcome":"APPROVED","outcome_data_json":"{}","prompt":"USER_COOKIE_CHOICE_GRANULAR_CONTROL","runtime":"SAHARA","source":"pft_user_cookie_choice","surface":"FACEBOOK_COMET"}}''' % (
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
        print(a.text)


# -------------------- Main execution --------------------
if __name__ == "__main__":
    # Khai báo cookie tại đây
    cookie = ""

    # Xử lý cookie
    if cookie == '':
        print('Chưa nhập cookie!')
    else:
        i = cookie
        try:
            tam = i.split('|')
            cookie = ''
            for j in tam:
                if 'datr' in j and 'c_user' in j:
                    cookie = j.strip()
                    break
            if cookie == '':
                luuloick(i)

            vitridatr = cookie.find('datr')
            if vitridatr <= 5:
                pass
            else:
                try:
                    ttdatr = cookie.split('datr')[1].strip()
                    checker = ttdatr.count(';')
                    if int(checker) == 1:
                        ttdatr = 'datr' + ttdatr
                        cookie = cookie.replace(ttdatr, '')
                        cookie = ttdatr + cookie
                    elif int(checker) == 0:
                        ttdatr = 'datr' + ttdatr
                        cookie = cookie.replace(ttdatr, '')
                        cookie = ttdatr + '; ' + cookie
                    else:
                        ttdatr = ttdatr.split(';')[0]
                        ttdatr = 'datr' + ttdatr + ';'
                        cookie = cookie.replace(ttdatr, '')
                        cookie = ttdatr + cookie
                except:
                    luuloick(i)
        except:
            luuloick(i)

        try:
            kiemtra = unlock(cookie, i)
            if kiemtra == 0:
                print(f'{luc}Acc out : ' + i)
            elif kiemtra == 1:
                luu(i)
                print(f'{vang}Ok : ' + i)
            elif kiemtra == 2:
                checkpoint(i)
                print(f'{red}Checkpoint : ' + i)
            elif kiemtra == 3:
                luuloick(i)
                print(f'{red}Looix login acc : ' + i)
            elif kiemtra == 4:
                no2fa(i)
                print(f'{red}acc no2fa : ' + i)
            elif kiemtra == 5:
                saipass(i)
                print(f'{red}acc sai pass : ' + i)
        except Exception as e:
            print(f"{red}lỗi khoong xacs dinh : " + i)
            luuloick(i)
            print(e)

        # Chạy phần REQUESTS_FACEBOOK với cùng cookie
        cookie2 = cookie.replace(' ', '')
        fb = REQUESTS_FACEBOOK(cookie2)
        fb.allow()