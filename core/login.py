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
import warnings
import threading
import concurrent.futures
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib3.exceptions import InsecureRequestWarning
from Crypto.Cipher import AES, PKCS1_v1_5
from Crypto.PublicKey import RSA
from Crypto.Random import get_random_bytes

# Tắt cảnh báo SSL khi sử dụng proxy
warnings.filterwarnings('ignore', category=InsecureRequestWarning)

# Global lock để chỉ 1 thread gọi API proxy tại 1 thời điểm
_proxy_lock = threading.Lock()
_last_proxy_fetch = 0  # Timestamp của lần cuối gọi API proxy
_proxy_cooldown = 3  # Giảm 3 giây giữa các lần gọi API proxy


class KiotProxy:
    """Class để tương tác với API KiotProxy"""
    API_URL = "https://api.kiotproxy.com/api/v1/proxies"

    # Các vùng có sẵn
    REGIONS = {
        'bac': 'Proxy miền Bắc',
        'trung': 'Proxy miền Trung',
        'nam': 'Proxy miền Nam',
        'random': 'Proxy ngẫu nhiên'
    }

    def __init__(self, proxy_key, region='random'):
        """
        Khởi tạo KiotProxy
        :param proxy_key: Key proxy từ KiotProxy
        :param region: Vùng proxy ('bac', 'trung', 'nam', 'random')
        """
        self.proxy_key = proxy_key
        self.region = region if region in self.REGIONS else 'random'
        self.proxy_data = None

    def get_new_proxy(self):
        """
        Lấy proxy mới từ KiotProxy API
        :return: dict chứa thông tin proxy hoặc None nếu thất bại
        """
        try:
            url = f"{self.API_URL}/new"
            params = {
                'key': self.proxy_key,
                'region': self.region
            }

            response = requests.get(url, params=params, timeout=30)
            data = response.json()

            if data.get('success') and data.get('data'):
                self.proxy_data = data['data']
                return self.proxy_data
            else:
                print(f"Lỗi lấy proxy: {data.get('message', 'Unknown error')}")
                return None

        except Exception as e:
            print(f"Lỗi kết nối KiotProxy: {e}")
            return None

    def get_current_proxy(self, retry_count=0, max_retries=3):
        """
        Lấy thông tin proxy hiện tại đang được gán với key
        :return: dict chứa thông tin proxy hoặc None nếu thất bại
        """
        try:
            url = f"{self.API_URL}/current"
            params = {
                'key': self.proxy_key
            }

            response = requests.get(url, params=params, timeout=30)
            data = response.json()

            if data.get('success') and data.get('data'):
                self.proxy_data = data['data']
                return self.proxy_data
            else:
                msg = data.get('message', 'Unknown error')
                print(f"Lỗi lấy proxy hiện tại: {msg}")
                
                # Nếu là lỗi "chưa đến hạn đổi", trích xuất thời gian chờ và retry
                import re
                match = re.search(r'Gửi lại sau (\d+) giây', msg)
                if match and retry_count < max_retries:
                    wait_time = int(match.group(1)) + 5
                    print(f"Đợi {wait_time}s rồi thử lại (lần {retry_count+1}/{max_retries})...")
                    time.sleep(wait_time)
                    return self.get_current_proxy(retry_count=retry_count+1, max_retries=max_retries)
                
                return None

        except Exception as e:
            print(f"Lỗi kết nối KiotProxy: {e}")
            return None

    def get_proxy_dict(self, proxy_type='http'):
        """
        Lấy proxy ở định dạng dict cho requests
        :param proxy_type: 'http' hoặc 'socks5'
        :return: dict proxy hoặc None
        """
        if not self.proxy_data:
            return None

        host = self.proxy_data.get('host')
        if proxy_type == 'socks5':
            port = self.proxy_data.get('socks5Port')
        else:
            port = self.proxy_data.get('httpPort')

        if host and port:
            return {
                'http': f'http://{host}:{port}',
                'https': f'http://{host}:{port}'
            }
        return None

    def get_socks5_proxy_dict(self):
        """
        Lấy proxy SOCKS5 ở định dạng dict cho requests
        :return: dict proxy socks5 hoặc None
        """
        if not self.proxy_data:
            return None

        host = self.proxy_data.get('host')
        socks5_port = self.proxy_data.get('socks5Port')

        if host and socks5_port:
            return {
                'http': f'socks5://{host}:{socks5_port}',
                'https': f'socks5://{host}:{socks5_port}'
            }
        return None

    def get_proxy_info(self):
        """
        Lấy thông tin chi tiết về proxy hiện tại
        :return: dict thông tin
        """
        if not self.proxy_data:
            return None

        return {
            'host': self.proxy_data.get('host'),
            'http': self.proxy_data.get('http'),
            'socks5': self.proxy_data.get('socks5'),
            'location': self.proxy_data.get('location'),
            'real_ip': self.proxy_data.get('realIpAddress'),
            'ttl': self.proxy_data.get('ttl'),
            'ttc': self.proxy_data.get('ttc'),
            'expiration_at': self.proxy_data.get('expirationAt')
        }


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
    
    def __init__(self, uid_phone_mail, password, twwwoo2fa="", machine_id=None, convert_token_to=None, convert_all_tokens=False, proxy=None):
        self.uid_phone_mail = uid_phone_mail
        self.twwwoo2fa = twwwoo2fa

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

        # Thiết lập proxy nếu được cung cấp
        self.proxy = proxy
        if self.proxy:
            self.session.proxies = self.proxy
            # Tắt xác thực SSL cho proxy nếu cần
            self.session.verify = False

        self.device_id = str(uuid.uuid4())
        self.adid = str(uuid.uuid4())
        self.secure_family_device_id = str(uuid.uuid4())
        self.machine_id = machine_id if machine_id else self._generate_machine_id()
        self.jazoest = ''.join(random.choices(string.digits, k=5))
        self.sim_serial = ''.join(random.choices(string.digits, k=20))

        self.headers = self._build_headers()
        self.data = self._build_data()
    
    @staticmethod
    def _generate_machine_id():
        return ''.join(random.choices(string.ascii_letters + string.digits, k=24))
    
    def _build_headers(self):
        headers = self.BASE_HEADERS.copy()
        headers.update({
            "x-fb-request-analytics-tags": '{"network_tags":{"product":"350685531728","retry_attempt":"0"},"application_tags":"unknown"}',
            "user-agent": "Dalvik/2.1.0 (Linux; U; Android 9; 23113RKC6C Build/PQ3A.190705.08211809) [FBAN/FB4A;FBAV/417.0.0.33.65;FBPN/com.facebook.katana;FBLC/vi_VN;FBBV/480086274;FBCR/MobiFone;FBMF/Redmi;FBBD/Redmi;FBDV/23113RKC6C;FBSV/9;FBCA/x86:armeabi-v7a;FBDM/{density=1.5,width=1280,height=720};FB_FW/1;FBRV/0;]"
        })
        return headers
    
    def _build_data(self):
        base_data = {
            "format": "json",
            "email": self.uid_phone_mail,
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
            "account_switcher_uids": f'["{self.uid_phone_mail}"]',
            "fb4a_shared_phone_cpl_experiment": "fb4a_shared_phone_nonce_cpl_at_risk_v3",
            "fb4a_shared_phone_cpl_group": "enable_v3_at_risk",
            "enroll_misauth": "false",
            "error_detail_type": "button_with_disabled",
            "source": "login",
            "machine_id": self.machine_id,
            "jazoest": self.jazoest,
            "meta_inf_fbmeta": "V2_UNTAGGED",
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
        if not self.twwwoo2fa:
            return {'success': False, 'error': 'Cần mã 2FA nhưng chưa được cung cấp'}
        
        try:
            twofactor_code = pyotp.TOTP(self.twwwoo2fa).now()
            
            data_2fa = {
                'locale': 'vi_VN',
                'format': 'json',
                'email': self.uid_phone_mail,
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
            response = self.session.post(self.API_URL, headers=self.headers, data=self.data)
            response_json = response.json()
            
            if 'access_token' in response_json:
                return self._parse_success_response(response_json)
            
            if 'error' in response_json:
                error_data = response_json.get('error', {}).get('error_data', {})
                
                if 'login_first_factor' in error_data and 'uid' in error_data:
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


def parse_session_string(session_str):
    """
    Parse session string hỗ trợ 2 định dạng:
    - Có 2FA: uid|password|2fa|cookie|token
    - Không 2FA: uid|password|cookie|token
    
    :param session_str: Chuỗi session cần parse
    :return: dict chứa uid, password, twofactor, machine_id (datr từ cookie)
    """
    try:
        # Split theo dấu |
        parts = session_str.split('|')
        
        if len(parts) < 2:
            return None
        
        uid = parts[0]
        password = parts[1]
        
        # Xác định format:
        # - Part 1: UID
        # - Part 2: Password  
        # - Part 3: Nếu empty (||) -> không có 2FA
        # - Part 3: Nếu chứa c_user= và datr= -> là cookie
        # - Part 3: Nếu 32 ký tự uppercase -> 2FA
        # - Part 4+: Cookie hoặc token
        
        twofactor = ""
        cookie_str = ""
        
        # Kiểm tra part 3
        if len(parts) >= 3:
            p3 = parts[2]
            if p3:  # Không empty
                if "c_user=" in p3 and "datr=" in p3:
                    # Part 3 là cookie
                    cookie_str = p3
                elif len(p3) == 32 and p3.isupper():
                    # Part 3 là 2FA (32 ký tự uppercase)
                    twofactor = p3
        
        # Tìm cookie trong các part còn lại (nếu chưa tìm thấy)
        if not cookie_str:
            for i in range(3, len(parts)):
                v = parts[i]
                if "c_user=" in v and "datr=" in v:
                    cookie_str = v
                    break
        
        # Trích xuất datr từ cookie
        machine_id = ""
        if cookie_str:
            # Tìm datr trong cookie string
            for cookie in cookie_str.split(';'):
                cookie = cookie.strip()
                if not cookie:
                    continue
                # Kiểm tra cả 2 dạng: datr=xxx hoặc datr= xxx
                if cookie.startswith('datr='):
                    machine_id = cookie[5:].strip()
                    break
                # Kiểm tra dạng: datr=xxx; hoặc cuối chuỗi
                if '=' in cookie:
                    name, value = cookie.split('=', 1)
                    if name.strip().lower() == 'datr':
                        machine_id = value.strip()
                        break
        
        print(f"  -> Machine ID (datr): {machine_id}")
        
        return {
            'uid': uid,
            'password': password,
            'twofactor': twofactor,
            'machine_id': machine_id,
            'cookie': cookie_str
        }
    except Exception as e:
        print(f"Lỗi parse session string: {e}")
        return None


def login_with_session(session_str, proxy_dict=None, convert_all_tokens=True, region='random'):
    """
    Đăng nhập Facebook từ session string
    
    :param session_str: Chuỗi session đã parse
    :param proxy_dict: Dict proxy cho requests
    :param convert_all_tokens: True để chuyển đổi tất cả token
    :param region: Vùng proxy ('bac', 'trung', 'nam', 'random')
    :return: Kết quả đăng nhập
    """
    # Parse session string
    session_data = parse_session_string(session_str)
    if not session_data:
        return {'success': False, 'error': 'Không thể parse session string'}
    
    uid = session_data['uid']
    password = session_data['password']
    twofactor = session_data['twofactor']
    machine_id = session_data['machine_id']
    
    print(f"UID: {uid}")
    print(f"Machine ID (datr): {machine_id}")
    print(f"2FA: {'Có' if twofactor else 'Không'}")
    
    # Khởi tạo FacebookLogin và đăng nhập
    fb_login = FacebookLogin(
        uid_phone_mail=uid,
        password=password,
        twwwoo2fa=twofactor,
        machine_id=machine_id,
        convert_all_tokens=convert_all_tokens,
        proxy=proxy_dict
    )
    
    return fb_login.login()


def check_account_die(uid, proxy_dict=None):
    """
    Kiểm tra account có die hay không bằng cách gọi API lấy ảnh profile
    
    :param uid: Facebook UID
    :param proxy_dict: Proxy dict (optional)
    :return: True nếu die, False nếu sống
    """
    url = f"https://graph.facebook.com/{uid}/picture?redirect=false"
    
    try:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/145.0.0.0 Safari/537.36",
            "Accept": "*/*",
            "Accept-Language": "vi,vi-VN;q=0.9,fr-FR;q=0.8,fr;q=0.7,en-US;q=0.6,en;q=0.5"
        }
        
        response = requests.get(url, headers=headers, proxies=proxy_dict, timeout=10)
        
        if response.status_code != 200:
            return True  # Không lấy được ảnh -> die
        
        data = response.json()
        
        if "data" not in data:
            return True
            
        img_data = data["data"]
        url = img_data.get("url", "")
        
        # Nếu có width -> SỐNG (dù is_silhouette có là true vẫn có ảnh)
        if "width" in img_data:
            return False
        
        # Nếu không có width -> DIE
        # Thường là ảnh mặc định .gif hoặc không có ảnh
        return True
        
    except Exception as e:
        print(f"  Lỗi kiểm tra die: {str(e)}")
        return True  # Lỗi thì coi như die


def login_session_thread(session_str, proxy_dict, result_dict, index, lock, check_die=True):
    """
    Hàm chạy trong thread để login một session
    
    :param session_str: Session string
    :param proxy_dict: Proxy dict (shared)
    :param result_dict: Dict để lưu kết quả (shared)
    :param index: Index của session
    :param lock: Threading lock để print
    """
    try:
        # Parse session string
        session_data = parse_session_string(session_str)
        if not session_data:
            with lock:
                result_dict[index] = None
            return
        
        uid = session_data['uid']
        password = session_data['password']
        twofactor = session_data['twofactor']
        machine_id = session_data['machine_id']
        cookie = session_data['cookie']
        
        with lock:
            print(f"[{index}] UID: {uid}")
            print(f"[{index}] Machine ID (datr): {machine_id}")
            print(f"[{index}] 2FA: {'Có' if twofactor else 'Không'}")
        
        # Kiểm tra die trước khi login
        if check_die:
            with lock:
                print(f"[{index}] 🔍 Kiểm tra account...")
            
            is_die = check_account_die(uid, proxy_dict)
            
            if is_die:
                with lock:
                    print(f"[{index}] ❌ Account DIE - Bỏ qua login")
                result_dict[index] = None
                return
            else:
                with lock:
                    print(f"[{index}] ✅ Account SỐNG - Tiếp tục login")
        
        # Login
        fb_login = FacebookLogin(
            uid_phone_mail=uid,
            password=password,
            twwwoo2fa=twofactor,
            machine_id=machine_id,
            convert_all_tokens=True,
            proxy=proxy_dict
        )
        
        result = fb_login.login()
        
        if result['success']:
            new_cookie = result['cookies']['string']
            new_token = result['original_token']['access_token']
            
            # Tạo session string theo format:
            # Có 2FA: uid|password|2fa|cookie|token
            # Không 2FA: uid|password|cookie|token
            if twofactor:
                new_session_string = f"{uid}|{password}|{twofactor}|{new_cookie}|{new_token}"
            else:
                new_session_string = f"{uid}|{password}|{new_cookie}|{new_token}"
            
            with lock:
                result_dict[index] = new_session_string
                print(f"[{index}] SUCCESS: {uid}")
                print(new_session_string)
        else:
            with lock:
                result_dict[index] = None
                print(f"[{index}] FAILED: {uid} - {result.get('error', 'Unknown error')}")
    
    except Exception as e:
        with lock:
            result_dict[index] = None
            print(f"[{index}] ERROR: {str(e)}")


def login_parallel(session_strings, proxy_keys, region='random', max_workers=10, delay=0, check_die=True, pre_proxy=None):
    """
    Login nhiều session song song
    
    :param session_strings: Danh sách session strings
    :param proxy_keys: Danh sách proxy keys
    :param region: Vùng proxy
    :param max_workers: Số luồng chạy song song (mặc định 10)
    :param delay: Số giây delay giữa các lần login (mặc định 0)
    :param check_die: Có kiểm tra die trước khi login không (mặc định True)
    :param pre_proxy: Proxy đã lấy trước đó, không cần gọi API proxy nữa
    :return: Dict kết quả {index: new_session_string hoặc None}
    """
    result_dict = {}
    lock = threading.Lock()
    
    print("=" * 80)
    print(f"LOGIN {len(session_strings)} SESSION | {max_workers} LUỒNG | DELAY: {delay}s")
    print("=" * 80)
    
    # Nếu đã có pre_proxy thì dùng trực tiếp, không gọi API nữa
    if pre_proxy:
        print(f"Dùng proxy đã có: {pre_proxy}")
        proxy_dict = pre_proxy
        proxy_info = {'http': 'pre_proxy'}
        used_key = proxy_keys[0] if proxy_keys else None
    else:
        # Thử từng proxy key cho đến khi lấy được proxy
        proxy_dict = None
        proxy_info = None
        used_key = None
        
        # Dùng lock để chỉ 1 thread gọi API proxy tại 1 thời điểm
        global _proxy_lock, _last_proxy_fetch, _proxy_cooldown
        
        with _proxy_lock:
            # Đợi nếu gọi quá gần (tránh rate limit)
            now = time.time()
            wait_time = _proxy_cooldown - (now - _last_proxy_fetch)
            if wait_time > 0:
                print(f"Đợi {wait_time:.1f}s trước khi gọi API proxy...")
                time.sleep(wait_time)
            
            _last_proxy_fetch = time.time()
            
            for key in proxy_keys:
                print(f"Thử proxy key: {key}")
                try:
                    kiot_proxy = KiotProxy(proxy_key=key, region=region)
                    
                    # Chỉ lấy proxy hiện tại (không xoay proxy mới)
                    proxy_data = kiot_proxy.get_current_proxy()
                    
                    if proxy_data is None:
                        # Thử lấy proxy mới nếu current không được
                        print(f"Current proxy không được, thử lấy proxy mới...")
                        proxy_data = kiot_proxy.get_new_proxy()
                    
                    if not proxy_data:
                        # Đợi 3s rồi thử lại current proxy
                        print(f"Lấy proxy new thất bại, đợi 3s rồi thử lại current...")
                        time.sleep(3)
                        proxy_data = kiot_proxy.get_current_proxy()
                    
                    if proxy_data:
                        proxy_info = kiot_proxy.get_proxy_info()
                        print(f"✓ Lấy proxy thành công: {proxy_info['http']}")
                        proxy_dict = kiot_proxy.get_proxy_dict('http')
                        used_key = key
                        break
                    else:
                        print(f"✗ Key {key}: Không lấy được proxy - Có thể do rate limit hoặc hết proxy")
                except Exception as e:
                    print(f"✗ Key {key}: Lỗi - {str(e)}")
    
    if not proxy_dict:
        if not pre_proxy:
            print("\n" + "=" * 80)
            print("KHÔNG LẤY ĐƯỢC PROXY TỪ TẤT CẢ KEYS!")
            print("Lý do có thể:")
            print("  - Rate limit: Gọi API quá nhiều lần trong thời gian ngắn")
            print("  - Proxy keys hết hạn hoặc không hợp lệ")
            print("  - Hết proxy trong tài khoản KiotProxy")
            print("=" * 80)
            return {}
        else:
            print("\n" + "=" * 80)
            print("PROXY ĐƯỢC TRUYỀN VÀO BỊ LỖI!")
            print("=" * 80)
            return {}
    
    if pre_proxy:
        print(f"\nSử dụng proxy đã lấy trước đó")
    else:
        print(f"\nSử dụng proxy: {proxy_info['http']} (Key: {used_key})")
        print(f"Location: {proxy_info['location']} | TTL: {proxy_info['ttl']}s | TTC: {proxy_info['ttc']}s")
    print("=" * 80)
    
    # Chạy login với số luồng theo max_workers
    # Mỗi session sẽ được cấp proxy riêng từ pool proxy_keys
    import random
    
    def get_proxy_for_index(index):
        """Lấy proxy cho từng index, xoay qua các keys với retry khi bị rate limit"""
        if not proxy_keys:
            return None, None, None
        key = proxy_keys[index % len(proxy_keys)]
        
        max_retries = 3
        for retry in range(max_retries):
            try:
                kp = KiotProxy(proxy_key=key, region=region)
                proxy_data = kp.get_current_proxy()
                if proxy_data is None:
                    proxy_data = kp.get_new_proxy()
                if proxy_data:
                    return kp.get_proxy_dict('http'), kp.get_proxy_info(), key
            except Exception as e:
                err_str = str(e)
                # Kiểm tra lỗi rate limit
                if "giới hạn" in err_str.lower() or "rate limit" in err_str.lower():
                    print(f"[{index}] Rate limit detected, đợi 5s và thử lại ({retry+1}/{max_retries})...")
                    time.sleep(5)
                    continue
                print(f"Lỗi lấy proxy cho session {index}: {e}")
                break
        return None, None, None
    
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = []
        for index, session_str in enumerate(session_strings):
            # Delay giữa mỗi lần login
            if index > 0 and delay > 0:
                time.sleep(delay)
                print(f"Đợi {delay}s trước khi login session [{index}]...")
            
            # Lấy proxy riêng cho session này
            pxy_dict, pxy_info, pxy_key = get_proxy_for_index(index)
            if pxy_dict:
                print(f"[{index}] Sử dụng proxy: {pxy_info['http'][:50]}... (Key: {pxy_key[:15]}...)")
            else:
                print(f"[{index}] Không lấy được proxy, thử dùng proxy chung...")
                pxy_dict = proxy_dict
            
            # Submit login task
            future = executor.submit(
                login_session_thread,
                session_str, pxy_dict, result_dict, index, lock, check_die
            )
            futures.append(future)
        
        # Đợi tất cả hoàn thành
        for index, future in enumerate(futures):
            try:
                future.result()
            except Exception as e:
                result_dict[index] = None
                print(f"[{index}] EXCEPTION: {str(e)}")
    
    print("\n" + "=" * 80)
    print(f"HOÀN THÀNH: {sum(1 for v in result_dict.values() if v)}/{len(session_strings)} THÀNH CÔNG")
    print("=" * 80)
    
    return result_dict

