import re
import random
import string
import json
import time
import requests
import uuid
try:
    from core import pyotp
except ImportError:
    import pyotp
import base64
import io
import struct
from Crypto.Cipher import AES, PKCS1_v1_5
from Crypto.PublicKey import RSA
from Crypto.Random import get_random_bytes


class KiotProxy:
    API_URL = "https://api.kiotproxy.com/api/v1/proxies"
    
    def __init__(self, proxy_key, region="random"):
        self.proxy_key = proxy_key
        self.region = region
        self.current_proxy = None
    
    def get_new_proxy(self):
        try:
            url = f"{self.API_URL}/new"
            params = {
                "key": self.proxy_key,
                "region": self.region
            }
            response = requests.get(url, params=params, timeout=30)
            data = response.json()
            
            if data.get("success"):
                proxy_data = data.get("data", {})
                self.current_proxy = {
                    "http": proxy_data.get("http"),
                    "socks5": proxy_data.get("socks5"),
                    "host": proxy_data.get("host"),
                    "httpPort": proxy_data.get("httpPort"),
                    "socks5Port": proxy_data.get("socks5Port"),
                    "location": proxy_data.get("location"),
                    "expirationAt": proxy_data.get("expirationAt"),
                    "ttl": proxy_data.get("ttl"),
                    "ttc": proxy_data.get("ttc")
                }
                return self.current_proxy
            else:
                raise Exception(data.get("message", "Failed to get proxy"))
        except Exception as e:
            raise Exception(f"Lỗi lấy proxy: {e}")
    
    def wait_for_proxy(self, max_retries=10, status_cb=None):
        """Đợi cho đến khi có proxy hợp lệ. status_cb(msg) để ghi log ra ngoài."""
        def _log(msg):
            if status_cb:
                status_cb(msg)
            else:
                print(msg)

        def _countdown(seconds, reason=""):
            for remaining in range(seconds, 0, -1):
                _log(f"[PROXY] ⏳ {reason}Thử lại sau {remaining}s…")
                time.sleep(1)

        for attempt in range(max_retries):
            try:
                _log(f"[PROXY] Đang lấy proxy… (lần {attempt + 1}/{max_retries})")
                proxy_data = self.get_new_proxy()
                _log(
                    f"[PROXY] ✔ Thành công: {proxy_data.get('host')}:{proxy_data.get('httpPort')}"
                    f" ({proxy_data.get('location')})"
                )
                return proxy_data
            except Exception as e:
                error_msg = str(e)
                _log(f"[PROXY] ✖ Lỗi lần {attempt + 1}: {error_msg}")

                wait_time_match = re.search(r'(\d+)\s*giây', error_msg)
                if wait_time_match:
                    wait_time = int(wait_time_match.group(1)) + 2
                    _countdown(wait_time)
                elif "chưa đến hạn đổi" in error_msg or "giới hạn gọi" in error_msg:
                    _countdown(32)
                else:
                    _countdown(5, "Lỗi không xác định — ")

        raise Exception("Không thể lấy proxy sau nhiều lần thử")
    
    def release_proxy(self):
        try:
            url = f"{self.API_URL}/out"
            params = {"key": self.proxy_key}
            response = requests.get(url, params=params, timeout=30)
            data = response.json()
            
            if data.get("success"):
                self.current_proxy = None
                return True
            return False
        except Exception as e:
            print(f"Lỗi giải phóng proxy: {e}")
            return False
    
    def get_proxies(self):
        if not self.current_proxy:
            self.get_new_proxy()
        return self.current_proxy
    
    def get_proxy_dict(self, proxy_type="http"):
        if not self.current_proxy:
            self.get_new_proxy()

        proxy = self.current_proxy.get(proxy_type, "")
        if proxy:
            # proxy có thể là "host:port" hoặc "http://host:port"
            # chỉ thêm prefix nếu chưa có
            if proxy.startswith("http://") or proxy.startswith("https://"):
                return {proxy_type: proxy}
            return {proxy_type: f"http://{proxy}"}
        return {}
    
    def try_get_proxy_with_wait_time(self):
        """
        Returns (proxy_data, None) on success.
        Returns (None, wait_seconds) if the API says "chưa đến hạn đổi. Gửi lại sau X giây".
        Raises Exception for any other error.
        """
        try:
            proxy_data = self.get_new_proxy()
            return proxy_data, None
        except Exception as e:
            error_msg = str(e)
            if "chưa đến hạn đổi" in error_msg or "Gửi lại sau" in error_msg:
                wait_match = re.search(r'(\d+)\s*giây', error_msg)
                wait_time = int(wait_match.group(1)) if wait_match else 30
                return None, wait_time
            raise

    def should_rotate(self):
        if self.current_proxy:
            ttc = self.current_proxy.get("ttc", 0)
            return ttc <= 10
        return True


class FacebookPasswordEncryptor:
    @staticmethod
    def get_public_key():
        try:
            url = 'https://b-graph.facebook.com/pwd_key_fetch'
            params = {
                'version': '2',
                'flow': 'CONTROLLER_INITIALIZATION',
                'method': 'GET',
                'fb_api_req_friendly_name': 'pwdKeyFetch',
                'fb_api_caller_class': 'com.facebook.auth.login.AuthOperations',
                'access_token': ""
            }
            response = requests.post(url, params=params).json()
            return response.get('public_key'), str(response.get('key_id', '25'))
        except Exception as e:
            raise Exception(f"Không thể lấy public key: {e}")

    @staticmethod
    def encrypt(password, public_key=None, key_id="25"):
        if public_key is None:
            public_key, key_id = FacebookPasswordEncryptor.get_public_key()

        try:
            rand_key = get_random_bytes(32)
            iv = get_random_bytes(12)
            
            pubkey = RSA.import_key(public_key)
            cipher_rsa = PKCS1_v1_5.new(pubkey)
            encrypted_rand_key = cipher_rsa.encrypt(rand_key)
            
            cipher_aes = AES.new(rand_key, AES.MODE_GCM, nonce=iv)
            current_time = int(time.time())
            cipher_aes.update(str(current_time).encode("utf-8"))
            encrypted_passwd, auth_tag = cipher_aes.encrypt_and_digest(password.encode("utf-8"))
            
            buf = io.BytesIO()
            buf.write(bytes([1, int(key_id)]))
            buf.write(iv)
            buf.write(struct.pack("<h", len(encrypted_rand_key)))
            buf.write(encrypted_rand_key)
            buf.write(auth_tag)
            buf.write(encrypted_passwd)
            
            encoded = base64.b64encode(buf.getvalue()).decode("utf-8")
            return f"#PWD_FB4A:2:{current_time}:{encoded}"
        except Exception as e:
            raise Exception(f"Lỗi khi mã hóa mật khẩu: {e}")


class FacebookAppTokens:
    APPS = {
        'FB_ANDROID': {'name': 'Facebook For Android', 'app_id': '350685531728'},
        'MESSENGER_ANDROID': {'name': 'Facebook Messenger For Android', 'app_id': '256002347743983'},
        'FB_LITE': {'name': 'Facebook For Lite', 'app_id': '275254692598279'},
        'MESSENGER_LITE': {'name': 'Facebook Messenger For Lite', 'app_id': '200424423651082'},
        'ADS_MANAGER_ANDROID': {'name': 'Ads Manager App For Android', 'app_id': '438142079694454'},
        'PAGES_MANAGER_ANDROID': {'name': 'Pages Manager For Android', 'app_id': '121876164619130'}
    }
    
    @staticmethod
    def get_app_id(app_key):
        app = FacebookAppTokens.APPS.get(app_key)
        return app['app_id'] if app else None
    
    @staticmethod
    def get_all_app_keys():
        return list(FacebookAppTokens.APPS.keys())
    
    @staticmethod
    def extract_token_prefix(token):
        for i, char in enumerate(token):
            if char.islower():
                return token[:i]
        return token


class FacebookLogin:
    API_URL = "https://b-graph.facebook.com/auth/login"
    ACCESS_TOKEN = ""
    API_KEY = ""
    SIG = "214049b9f17c38bd767de53752b53946"
    
    # Random User-Agent list for login
    USER_AGENTS = [
        "Dalvik/2.1.0 (Linux; U; Android 10; SM-T290 Build/QP1A.190711.020) [FBAN/FB4A;FBAV/543.0.0.55.73;FBBV/846638243;FBDM/{density=2.75,width=1440,height=2560};FBLC/en_US;FBRV/0;FBCR/Viettel;FBMF/Samsung;FBBD/Samsung;FBPN/com.facebook.katana;FBDV/SCH-R820;FBSV/10;FBOP/1;FBCA/x86_64:arm64-v8a;]",
        "Dalvik/2.1.0 (Linux; U; Android 10; SM-T290 Build/QP1A.190711.020) [FBAN/FB4A;FBAV/543.0.0.55.73;FBBV/846638243;FBDM/{density=2.75,width=1440,height=2560};FBLC/en_US;FBRV/0;FBCR/S-Phone;FBMF/Samsung;FBBD/Samsung;FBPN/com.facebook.katana;FBDV/SCH-I959;FBSV/10;FBOP/1;FBCA/x86_64:arm64-v8a;]",
        "Dalvik/2.1.0 (Linux; U; Android 10; SM-T290 Build/QP1A.190711.020) [FBAN/FB4A;FBAV/543.0.0.55.73;FBBV/846638243;FBDM/{density=2.75,width=1440,height=2560};FBLC/en_US;FBRV/0;FBCR/Vinafone;FBMF/Samsung;FBBD/Samsung;FBPN/com.facebook.katana;FBDV/SM-T290;FBSV/10;FBOP/1;FBCA/x86_64:arm64-v8a;]",
        "Dalvik/2.1.0 (Linux; U; Android 10; SM-T290 Build/QP1A.190711.020) [FBAN/FB4A;FBAV/543.0.0.55.73;FBBV/846638243;FBDM/{density=2.75,width=1440,height=2560};FBLC/en_US;FBRV/0;FBCR/HT-Mobile;FBMF/Samsung;FBBD/Samsung;FBPN/com.facebook.katana;FBDV/SM-G360BT;FBSV/10;FBOP/1;FBCA/x86_64:arm64-v8a;]"
    ]
    
    BASE_HEADERS = {
        "content-type": "application/x-www-form-urlencoded",
        "x-fb-net-hni": "45201",
        "zero-rated": "0",
        "x-fb-sim-hni": "45201",
        "x-fb-connection-quality": "EXCELLENT",
        "x-fb-friendly-name": "authenticate",
        "x-fb-connection-bandwidth": "78032897",
        "x-tigon-is-retry": "False",
        "authorization": "OAuth null",
        "x-fb-connection-type": "WIFI",
        "x-fb-device-group": "3342",
        "priority": "u=3,i",
        "x-fb-http-engine": "Liger",
        "x-fb-client-ip": "True",
        "x-fb-server-cluster": "True"
    }
    
    def __init__(self, uid, password, two2fa="", machine_id=None, convert_token_to=None, convert_all_tokens=False, proxy_key=None, proxy_region="random", proxy_type="http", proxy_dict=None, log_callback=None):
        self.uid = uid
        self.two2fa = two2fa
        self.log_callback = log_callback if log_callback else print
        
        if password.startswith("#PWD_FB4A"):
            self.password = password
        else:
            self.password = FacebookPasswordEncryptor.encrypt(password)
        
        if convert_all_tokens:
            self.convert_token_to = FacebookAppTokens.get_all_app_keys()
        elif convert_token_to:
            self.convert_token_to = convert_token_to if isinstance(convert_token_to, list) else [convert_token_to]
        else:
            self.convert_token_to = []
        
        self.session = requests.Session()
        
        self.proxy_key = proxy_key
        self.proxy_type = proxy_type
        self.proxy_region = proxy_region
        self.kiot_proxy = None
        
        if proxy_dict:
            # Dùng proxy đã lấy sẵn từ bên ngoài, không gọi API proxy nữa
            self.session.proxies.update(proxy_dict)
        elif self.proxy_key:
            try:
                self.kiot_proxy = KiotProxy(self.proxy_key, self.proxy_region)
                proxy_data = self.kiot_proxy.wait_for_proxy(max_retries=10)
                fetched_dict = self.kiot_proxy.get_proxy_dict(self.proxy_type)
                self.session.proxies.update(fetched_dict)
                print(f"[PROXY] Đã kết nối proxy: {proxy_data.get('host')}:{proxy_data.get(self.proxy_type + 'Port')} ({proxy_data.get('location')})")
            except Exception as e:
                print(f"[PROXY] Lỗi kết nối proxy: {e}")
                raise Exception(f"Không thể lấy proxy: {e}")
        
        self.device_id = machine_id if machine_id else self._stable_device_id(self.uid)
        self.adid = self._stable_device_id(self.uid + "_adid")
        self.secure_family_device_id = self._stable_device_id(self.uid + "_sfd")
        self.machine_id = machine_id if machine_id else self._generate_machine_id(self.uid)
        self.jazoest = ''.join(random.choices(string.digits, k=5))
        self.sim_serial = ''.join(random.choices(string.digits, k=20))
        
        self.headers = self._build_headers()
        self.data = self._build_data()
        
        # Log User-Agent đang sử dụng
        import sys
        ua = self.headers.get("user-agent", "")
        if "FBCR" in ua:
            carrier = ua.split("FBCR/")[1].split(";")[0] if "FBCR/" in ua else "Unknown"
            self.log_callback(f"[UA] User-Agent: {carrier}")
    
    @staticmethod
    def _generate_machine_id(seed=None):
        """Tạo machine_id ổn định từ seed (uid)."""
        import hashlib
        raw = hashlib.md5(str(seed).encode()).hexdigest()
        return raw[:24]

    @staticmethod
    def _stable_device_id(uid=None):
        """Tạo device_id ổn định từ uid (hoặc random nếu không có uid)."""
        import hashlib
        uid_str = str(uid) if uid else str(uuid.uuid4())
        raw = hashlib.md5(uid_str.encode()).hexdigest()
        return raw[:8] + '-' + raw[8:12] + '-4' + raw[13:16] + '-a' + raw[16:20] + '-' + raw[20:32]
    
    def _build_headers(self):
        headers = self.BASE_HEADERS.copy()
        random_ua = random.choice(self.USER_AGENTS)
        headers.update({
            "x-fb-request-analytics-tags": '{"network_tags":{"product":"350685531728","retry_attempt":"0"},"application_tags":"unknown"}',
            "user-agent": random_ua
        })
        return headers
    
    def _build_data(self):
        base_data = {
            "format": "json",
            "email": self.uid,
            "password": self.password,
            "credentials_type": "password",
            "generate_session_cookies": "1",
            "locale": "vi_VN",
            "client_country_code": "VN",
            "api_key": self.API_KEY,
            "access_token": self.ACCESS_TOKEN
        }
        
        base_data.update({
            "adid": self.adid,
            "device_id": self.device_id,
            "generate_analytics_claim": "1",
            "community_id": "",
            "linked_guest_account_userid": "",
            "cpl": "true",
            "try_num": "1",
            "family_device_id": self.device_id,
            "secure_family_device_id": self.secure_family_device_id,
            "sim_serials": f'["{self.sim_serial}"]',
            "openid_flow": "android_login",
            "openid_provider": "google",
            "openid_tokens": "[]",
            "account_switcher_uids": f'["{self.uid}"]',
            "fb4a_shared_phone_cpl_experiment": "fb4a_shared_phone_nonce_cpl_at_risk_v3",
            "fb4a_shared_phone_cpl_group": "enable_v3_at_risk",
            "enroll_misauth": "false",
            "error_detail_type": "button_with_disabled",
            "source": "login",
            "machine_id": self.machine_id,
            "jazoest": self.jazoest,
            "meta_inf_fbmeta": "V2_UNTAGGED",
            "fb_api_analytics_tags": '{"additional_data_node":"","connection_class":"EXCELLENT"}',
            "advertiser_id": self.adid,
            "encrypted_msisdn": "",
            "currently_logged_in_userid": "0",
            "fb_api_req_friendly_name": "authenticate",
            "fb_api_caller_class": "Fb4aAuthHandler",
            "sig": self.SIG
        })
        
        return base_data
    
    def _convert_token(self, access_token, target_app):
        try:
            app_id = FacebookAppTokens.get_app_id(target_app)
            if not app_id:
                return None
            
            response = requests.post(
                'https://api.facebook.com/method/auth.getSessionforApp',
                data={
                    'access_token': access_token,
                    'format': 'json',
                    'new_app_id': app_id,
                    'generate_session_cookies': '1'
                }
            )
            
            result = response.json()
            
            if 'access_token' in result:
                token = result['access_token']
                prefix = FacebookAppTokens.extract_token_prefix(token)
                
                cookies_dict = {}
                cookies_string = ""
                
                if 'session_cookies' in result:
                    for cookie in result['session_cookies']:
                        cookies_dict[cookie['name']] = cookie['value']
                        cookies_string += f"{cookie['name']}={cookie['value']}; "
                
                return {
                    'token_prefix': prefix,
                    'access_token': token,
                    'cookies': {
                        'dict': cookies_dict,
                        'string': cookies_string.rstrip('; ')
                    }
                }
            
            return None
                
        except:
            return None
    
    def _parse_success_response(self, response_json):
        original_token = response_json.get('access_token')
        original_prefix = FacebookAppTokens.extract_token_prefix(original_token)
        
        result = {
            'success': True,
            'original_token': {
                'token_prefix': original_prefix,
                'access_token': original_token
            },
            'cookies': {}
        }
        
        if 'session_cookies' in response_json:
            cookies_dict = {}
            cookies_string = ""
            for cookie in response_json['session_cookies']:
                cookies_dict[cookie['name']] = cookie['value']
                cookies_string += f"{cookie['name']}={cookie['value']}; "
            result['cookies'] = {
                'dict': cookies_dict,
                'string': cookies_string.rstrip('; ')
            }
        
        if self.convert_token_to:
            result['converted_tokens'] = {}
            for target_app in self.convert_token_to:
                converted = self._convert_token(original_token, target_app)
                if converted:
                    result['converted_tokens'][target_app] = converted
        
        return result
    
    def _handle_2fa(self, error_data):
        if not self.two2fa:
            return {'success': False, 'error': 'Cần mã 2FA nhưng chưa được cung cấp'}
        
        try:
            twofactor_code = pyotp.TOTP(self.two2fa).now()
            
            data_2fa = {
                'locale': 'vi_VN',
                'format': 'json',
                'email': self.uid,
                'device_id': self.device_id,
                'access_token': self.ACCESS_TOKEN,
                'generate_session_cookies': 'true',
                'generate_machine_id': '1',
                'twofactor_code': twofactor_code,
                'credentials_type': 'two_factor',
                'error_detail_type': 'button_with_disabled',
                'first_factor': error_data['login_first_factor'],
                'password': self.password,
                'userid': error_data['uid'],
                'machine_id': error_data['login_first_factor']
            }
            
            response = self.session.post(self.API_URL, data=data_2fa, headers=self.headers)
            response_json = response.json()
            
            if 'access_token' in response_json:
                return self._parse_success_response(response_json)
            elif 'error' in response_json:
                return {
                    'success': False,
                    'error': response_json['error'].get('message', 'Unknown error')
                }
            
        except Exception as e:
            return {'success': False, 'error': f'Lỗi 2FA: {str(e)}'}
    
    def login(self):
        try:
            if self.kiot_proxy and self.kiot_proxy.should_rotate():
                try:
                    self.kiot_proxy.release_proxy()
                    proxy_data = self.kiot_proxy.get_new_proxy()
                    proxy_dict = self.kiot_proxy.get_proxy_dict(self.proxy_type)
                    self.session.proxies.update(proxy_dict)
                    print(f"[PROXY] Đã đổi proxy mới: {proxy_data.get('host')}:{proxy_data.get(self.proxy_type + 'Port')} ({proxy_data.get('location')})")
                except Exception as e:
                    print(f"[PROXY] Lỗi đổi proxy: {e}")
            
            response = self.session.post(self.API_URL, headers=self.headers, data=self.data)
            response_json = response.json()
            
            if 'access_token' in response_json:
                # Giữ proxy đến khi user gọi release_proxy()
                return self._parse_success_response(response_json)
            
            if 'error' in response_json:
                error_data = response_json.get('error', {}).get('error_data', {})

                if self.two2fa and 'login_first_factor' in error_data and 'uid' in error_data:
                    return self._handle_2fa(error_data)

                return {
                    'success': False,
                    'error': response_json['error'].get('message', 'Unknown error'),
                    'error_user_msg': response_json['error'].get('error_user_msg')
                }
            
            return {'success': False, 'error': 'Unknown response format'}
            
        except json.JSONDecodeError:
            return {'success': False, 'error': 'Response không phải JSON hợp lệ'}
        except Exception as e:
            return {'success': False, 'error': str(e)}
