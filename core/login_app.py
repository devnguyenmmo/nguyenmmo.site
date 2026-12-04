# -*- coding: utf-8 -*-
"""
Facebook Android App (FB4A Katana CAA Bloks) Login API
Hardcoded chuẩn 100% theo các gói tin trong file v1.har:
- App: com.facebook.katana (v576.0.0.42.73, build 1050971750, AppID 350685531728)
- Headers, Tokens, Variables & Context hardcoded chuẩn như HAR.
"""

import os
import uuid
import re
import io
import time
import json
import struct
import base64
import argparse
import random
import string
import requests
import urllib3
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from Crypto.Cipher import AES, PKCS1_v1_5
from Crypto.PublicKey import RSA
from Crypto.Random import get_random_bytes
try:
    from core import pyotp
except ImportError:
    import pyotp
from colorama import Fore, Style, init

init(autoreset=True)
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# ================== LOGGING ==================
def log_info(msg):    print(Fore.CYAN + f"[*] {msg}" + Style.RESET_ALL)
def log_success(msg): print(Fore.GREEN + f"[+] {msg}" + Style.RESET_ALL)
def log_warning(msg): print(Fore.YELLOW + f"[!] {msg}" + Style.RESET_ALL)
def log_error(msg):   print(Fore.RED + f"[-] {msg}" + Style.RESET_ALL)
data_login = ""
proxy = ""
machine_id = ""


def generate_machine_id():
    chars = string.ascii_letters + string.digits + "_-"
    return "".join(random.choice(chars) for _ in range(24))
 

# ================== CÁC GIÁ TRỊ HARDCODE CHUẨN TỪ V1.HAR ==================
DEVICE_ID_DEFAULT = ""
FAMILY_DEVICE_ID_DEFAULT = ""
SECURE_FAMILY_DEVICE_ID_DEFAULT = ""
WATERFALL_ID_DEFAULT = ""
HEADERS_INFRA_FLOW_ID_DEFAULT = ""
OAUTH_TOKEN = ""

DEVICE_ID = DEVICE_ID_DEFAULT
FAMILY_DEVICE_ID = FAMILY_DEVICE_ID_DEFAULT
SECURE_FAMILY_DEVICE_ID = SECURE_FAMILY_DEVICE_ID_DEFAULT
MACHINE_ID = machine_id
WATERFALL_ID = WATERFALL_ID_DEFAULT
HEADERS_INFRA_FLOW_ID = HEADERS_INFRA_FLOW_ID_DEFAULT

# Account Access Context (aac) từ HAR
AAC_TOKEN = (
    ""
)

# client_doc_id cố định từ FB4A v576.0.0.42.73
DOC_ID_ACTION = "11994080423138743378838291890"  # FbBloksActionRootQuery
DOC_ID_APP    = "1053734617140496725308617676"   # FbBloksAppRootQuery

# Headers chung chuẩn 100% từ Entry 3 / 63 trong HAR
BASE_HEADERS = {
    "x-fb-rmd": "state=URL_ELIGIBLE",
    "User-Agent": "[FBAN/FB4A;FBAV/576.0.0.42.73;FBBV/1050971750;FBDM/{density=0.75,width=320,height=480};FBLC/en_US;FBRV/0;FBCR/MobiFone;FBMF/;FBBD/;FBPN/com.facebook.katana;FBDV/;FBSV/;FBOP/1;FBCA/:arm64-v8a;]",
    "X-ZERO-F-DEVICE-ID": DEVICE_ID,
    "x-graphql-request-purpose": "fetch",
    "x-meta-tasos-congestion-config": "v6_1",
    "x-graphql-client-library": "graphservice",
    "x-zero-eh": "",
    "x-fb-device-group": "6585",
    "X-FB-Integrity-Machine-Id": MACHINE_ID,
    "x-meta-tasos-tlbwe-config": "quic_transport_bwe:config_33_75_nk",
    "x-fb-appnetsession-nid": "",
    "X-FB-SIM-HNI": "45201",
    "Content-Type": "application/x-www-form-urlencoded",
    "Authorization": OAUTH_TOKEN,
    "X-FB-Connection-Type": "WIFI",
    "X-FB-Net-HNI": "45201",
    "X-Meta-ZCA": "empty_token",
    "app-scope-id-header": DEVICE_ID,
    "X-Meta-USDID": "",
    "X-FB-Network-Properties": "VPN;Metered;Validated;",
    "Priority": "u=0",
    "x-fb-qpl-active-flows-json": '{"schema_version":"v3","inprogress_qpls":[],"snapshot_attributes":{}}',
    "x-meta-enable-tasos-ss-bwe": "1",
    "x-fb-tasos-experimental": "1",
    "X-FB-Request-Analytics-Tags": '{"network_tags":{"product":"350685531728","request_category":"graphql","purpose":"fetch","retry_attempt":"0"},"application_tags":"graphservice"}',
    "x-fb-tasos-td-v2-config": "prod_android",
    "x-meta-tasos-dcc-constraint": "active=0;dcc=0;level=none;mode=0",
    "x-tigon-is-retry": "False",
    "x-fb-appnetsession-sid": "",
    "Accept-Encoding": "gzip, deflate",
    "X-FB-HTTP-Engine": "Tigon/Liger",
    "x-fb-client-ip": "True",
    "x-fb-server-cluster": "True",
    "x-fb-conn-uuid-client": "",
    "Connection": "keep-alive"
}

# Context Bloks NT Context chuẩn từ HAR
NT_CONTEXT = {
    "using_white_navbar": True,
    "styles_id": "0c28c2fb31d4e397db6494e82e716e1b",
    "pixel_ratio": 1,
    "is_push_on": True,
    "is_flipper_enabled": False,
    "android_device_performance_class": None,
    "debug_tooling_metadata_token": None,
    "gpu_memory_mb": None,
    "theme_params": [
        {"value": ["three_neutral_gray"], "design_system_name": "XMDS"},
        {"value": ["DARKER_PRIMARY_DEEMPHASIZED_BUTTON_BACKGROUND_TEST"], "design_system_name": "FDS"}
    ],
    "bloks_version": "14d1c55d115409a68cfa6b14990df38004d4c8a1dd85e461d8d1db00d239e454",
    "android_os_api_level": 28
}

# Network & SIM Info từ HAR
NETWORK_INFO = {
    "active_subscriptions_info": None,
    "default_subscription_info": {
        "network_type": None,
        "is_data_roaming": 1,
        "is_esim": None,
        "is_gsm_roaming": 0,
        "is_sim_sms_capable": None,
        "is_mobile_data_enabled": 0,
        "sim_carrier_id": 1299,
        "sim_carrier_id_name": None,
        "sim_state": 5,
        "sim_operator": "45201",
        "sim_operator_name": "Vietnam Mobile Telecom Services Company (VMS)",
        "signal_strength": None,
        "group_id_level_1": None,
        "network_operator": "45201"
    },
    "is_airplane_mode": 0,
    "is_active_network_cellular": 0,
    "is_device_sms_capable": 1,
    "sim_count": 1,
    "is_wifi": 0
}


# ================== MÃ HÓA MẬT KHẨU FB4A ==================
class FacebookPasswordEncryptor:
    FALLBACK_PUBLIC_KEY = (
        "-----BEGIN PUBLIC KEY-----\n"
        "MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEA3u8G+AIiUThPGp+dMt3i\n"
        "OgLmJRm+0i3/V3HSE/ihZYokegGaybIlUOY/Gi23rYLae86dSVPlEmNzBoGSAnvd\n"
        "MXwRrnkJl6W2ByV1itjADjaZ+FHjIjdKDzlWGqz/m3jkK4PgbbM/9c+bYAn7lpIc\n"
        "j6PggpoazNQ3r4PwcMNCX0l/Rci4GvedI6wzmp8ED9H/ptB37LdvBE1rpSK0xxfX\n"
        "BI/yo3PL29g1zElDF6D/oiGfu4GTcimyidIJAiRf5N9QOW7i3aSCiN0lwWh5Qq5/\n"
        "Gv6k+UE5MRYRUONZl6pDIpuO0cz4v5bbZGtTIOJm7elpWqqILPrY2QRNacl7nSFa\n"
        "4wIDAQAB\n"
        "-----END PUBLIC KEY-----\n"
    )
    _cached_key = None
    _cached_key_id = "42"

    @classmethod
    def get_public_key(cls, session=None):
        if cls._cached_key:
            return cls._cached_key, cls._cached_key_id
        url = "https://b-graph.facebook.com/pwd_key_fetch"
        params = {
            "version": "2",
            "flow": "CONTROLLER_INITIALIZATION",
            "method": "GET",
            "fb_api_req_friendly_name": "pwdKeyFetch",
            "fb_api_caller_class": "com.facebook.auth.login.AuthOperations",
            "access_token": ""
        }
        try:
            http = session or requests
            res = http.post(url, params=params, timeout=10)
            data = res.json()
            if "public_key" in data and "key_id" in data:
                cls._cached_key = data["public_key"]
                cls._cached_key_id = str(data["key_id"])
                return cls._cached_key, cls._cached_key_id
        except Exception:
            pass
        return cls.FALLBACK_PUBLIC_KEY, cls._cached_key_id

    @classmethod
    def encrypt(cls, password: str, session=None) -> str:
        if password.startswith("#PWD_FB4A:"):
            return password
        public_key, key_id = cls.get_public_key(session)
        rand_key = get_random_bytes(32)
        iv = get_random_bytes(12)

        pubkey_obj = RSA.import_key(public_key)
        cipher_rsa = PKCS1_v1_5.new(pubkey_obj)
        encrypted_rand_key = cipher_rsa.encrypt(rand_key)

        cipher_aes = AES.new(rand_key, AES.MODE_GCM, nonce=iv)
        cur_time = int(time.time())
        cipher_aes.update(str(cur_time).encode("utf-8"))
        encrypted_passwd, auth_tag = cipher_aes.encrypt_and_digest(password.encode("utf-8"))

        buf = io.BytesIO()
        buf.write(bytes([1, int(key_id)]))
        buf.write(iv)
        buf.write(struct.pack("<h", len(encrypted_rand_key)))
        buf.write(encrypted_rand_key)
        buf.write(auth_tag)
        buf.write(encrypted_passwd)

        encoded = base64.b64encode(buf.getvalue()).decode("utf-8")
        return f"#PWD_FB4A:2:{cur_time}:{encoded}"


# ================== MAIN CLASS ==================
class FacebookAppLogin:
    GRAPHQL_URL = "https://b-graph.facebook.com/graphql"
    AUTH_SESSION_URL = "https://api.facebook.com/method/auth.getSessionforApp"

    def __init__(
        self,
        username="",
        password="",
        two2fa="",
        proxy=proxy,
        machine_id=None,
        device_id=None,
        random_device=True,
        log_cb=None,
        prompt_cb=None,
        allow_prompt_otp: bool = False
    ):
        self.username = str(username).strip()
        self.raw_password = str(password).strip()
        self.two2fa = str(two2fa).strip() if two2fa else ""
        self.proxy = proxy
        self.log_cb = log_cb or self._default_log
        self.prompt_cb = prompt_cb
        self.random_device = random_device
        self.allow_prompt_otp = allow_prompt_otp

        # Cách 3: Random hóa dấu vân tay thiết bị để tránh bị "sai pass ảo" do fingerprint collusion
        if self.random_device:
            self.device_id = device_id or str(uuid.uuid4())
            self.family_device_id = self.device_id
            self.secure_family_device_id = str(uuid.uuid4())
            self.waterfall_id = str(uuid.uuid4())
            self.headers_infra_flow_id = str(uuid.uuid4())
            configured_mid = machine_id if machine_id else globals().get("machine_id", "")
            self.machine_id = configured_mid if configured_mid else generate_machine_id()
            self.aac = None
        else:
            self.device_id = device_id or DEVICE_ID_DEFAULT
            self.family_device_id = FAMILY_DEVICE_ID_DEFAULT
            self.secure_family_device_id = SECURE_FAMILY_DEVICE_ID_DEFAULT
            self.waterfall_id = WATERFALL_ID_DEFAULT
            self.headers_infra_flow_id = HEADERS_INFRA_FLOW_ID_DEFAULT
            configured_mid = machine_id if machine_id else globals().get("machine_id", "")
            self.machine_id = configured_mid if configured_mid else ""
            self.aac = AAC_TOKEN

        self._init_session()

    def _default_log(self, level, msg):
        if level == "info":    log_info(msg)
        elif level == "success": log_success(msg)
        elif level == "warning": log_warning(msg)
        elif level == "error":   log_error(msg)
        else: print(msg)

    def _prompt(self, msg, title="Xác nhận"):
        if not self.allow_prompt_otp:
            return ""
        if self.prompt_cb:
            return self.prompt_cb(msg, title)
        try:
            return input(f"{msg}: ").strip()
        except EOFError:
            return ""

    def _format_proxy(self, proxy_str):
        if not proxy_str:
            return None
        if "://" in proxy_str:
            return proxy_str
        parts = proxy_str.split(":")
        if len(parts) == 4:
            host, port, user, pwd = parts
            return f"http://{user}:{pwd}@{host}:{port}"
        elif len(parts) == 2:
            host, port = parts
            return f"http://{host}:{port}"
        return f"http://{proxy_str}"

    def _init_session(self):
        self.session = requests.Session()
        retry = Retry(total=2, connect=2, read=2, backoff_factor=0.5, status_forcelist=(502, 503, 504), raise_on_status=False)
        adapter = HTTPAdapter(max_retries=retry, pool_connections=5, pool_maxsize=5)
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)

        if self.proxy:
            p = self._format_proxy(self.proxy)
            self.session.proxies = {"http": p, "https": p}
            self.log_cb("info", f"Sử dụng Proxy: {p}")

        # Nạp toàn bộ headers chuẩn từ HAR và cập nhật theo device ID / machine ID phiên hiện tại
        headers = dict(BASE_HEADERS)
        headers["X-ZERO-F-DEVICE-ID"] = self.device_id
        headers["app-scope-id-header"] = self.device_id
        headers["X-FB-Integrity-Machine-Id"] = self.machine_id
        if self.random_device:
            headers["x-zero-eh"] = uuid.uuid4().hex
            headers["x-fb-appnetsession-sid"] = uuid.uuid4().hex
            headers["x-fb-appnetsession-nid"] = f"{uuid.uuid4().hex},Unknown"
            headers["x-fb-conn-uuid-client"] = base64.b64encode(os.urandom(16)).decode("utf-8")
        self.session.headers.update(headers)

    def _extract_context_data(self, text: str):
        patterns = [
            r'two_step_verification_context.+?([A-Za-z0-9_|-]{80,})',
            r'two_step_verification_context\\\\*\"[^\"]*?\\\\*\"([^\\\\\"]+)\\\\*\"',
            r'context_data\\\\\\\"\\\\*:\s*\\\\\\\"([^\\\\\"]+)\\\\\\\"',
            r'context_data\\\\\":\s*\\\\\"([^\\\\\"]+)\\\\\"',
            r'context_data\":\s*\"([^\"\']+)\"',
            r'context_data[^\"]*?\"([A-Za-z0-9_|-]{50,})\"',
            r'\"((?:Ad|AW)[A-Za-z0-9_|-]{50,})\"',
            r'((?:Ad|AW)[A-Za-z0-9_|-]{50,})'
        ]
        for p in patterns:
            m = re.search(p, text)
            if m:
                return m.group(1)
        return None

    def _extract_session(self, text: str):
        token_m = re.search(r'(EAAA[A-Za-z0-9_-]{50,})', text)
        if not token_m:
            token_m = re.search(r'access_token[^A-Za-z0-9_]+(EAAAA[A-Za-z0-9]+)', text)
        uid_m = re.search(r'uid[^0-9]+([0-9]{10,20})', text)
        secret_m = re.search(r'secret[^a-f0-9]+([a-f0-9]{32})', text)
        session_key_m = re.search(r'session_key[^0-9A-Za-z]+([0-9\.]+[A-Za-z0-9_\.\-]+)', text)

        embedded_cookies = {}
        for m in re.finditer(r'["\']name["\']\s*:\s*["\']([^"\']+)["\']\s*,\s*["\']value["\']\s*:\s*["\']([^"\']+)["\']', text):
            embedded_cookies[m.group(1)] = m.group(2)

        if token_m:
            return {
                "access_token": token_m.group(1),
                "uid": uid_m.group(1) if uid_m else self.username,
                "secret": secret_m.group(1) if secret_m else None,
                "session_key": session_key_m.group(1) if session_key_m else None,
                "embedded_cookies": embedded_cookies
            }
        return None

    def _analyze_challenge_screen(self, screen_text: str):
        if not screen_text:
            return {"type": "UNKNOWN", "target": "", "message": ""}
        clean_text = screen_text.replace(r"\/", "/")
        try:
            unescaped = clean_text.encode().decode('unicode_escape', errors='ignore')
        except Exception:
            unescaped = clean_text

        # 1. Kiểm tra Email challenge
        is_email = (
            "email_challenge" in screen_text
            or "Check your email" in unescaped
            or "We sent a code to your email" in unescaped
            or "Enter the code we sent to" in unescaped
            or "CAA_ACCOUNT_RECOVERY_CODE_ENTRY" in screen_text
            or (("@" in unescaped) and any(k in unescaped.lower() for k in ["email", "sent", "code", "inbox", "address"]))
        )
        email_match = re.search(r"Enter the code we sent to\s+([a-zA-Z0-9_\.\*\-]+\@[a-zA-Z0-9\.\-]+\.[a-zA-Z]{2,})", unescaped, re.I)
        if not email_match:
            email_match = re.search(r"([a-zA-Z0-9_\.\*\-]+\@[a-zA-Z0-9\.\-]+\.[a-zA-Z]{2,})", unescaped)
        email_hint = email_match.group(1).strip() if email_match else ""
        if is_email or email_hint:
            return {
                "type": "EMAIL",
                "target": email_hint,
                "message": f"Mã xác nhận gửi về Email ({email_hint})" if email_hint else "Mã xác nhận gửi về Email"
            }

        # 2. Kiểm tra SMS challenge
        is_sms = (
            "sms_challenge" in screen_text
            or "Check your text messages" in unescaped
            or "sent a text" in unescaped.lower()
            or "sent to your mobile" in unescaped.lower()
        )
        phone_match = re.search(r"(?:sent (?:a text|the code) to|sent to your mobile)\s+([^\"]+)", unescaped, re.I)
        phone_hint = phone_match.group(1).strip() if phone_match else ""
        if is_sms or phone_hint:
            return {
                "type": "SMS",
                "target": phone_hint,
                "message": f"Mã xác nhận gửi qua tin nhắn SMS ({phone_hint})" if phone_hint else "Mã xác nhận gửi qua SMS"
            }

        # 3. Phê duyệt trên thiết bị khác (Device Approval)
        if any(k in unescaped.lower() for k in ["approve from another device", "check another device", "approve_notification", "login approval"]):
            return {
                "type": "DEVICE_APPROVAL",
                "target": "",
                "message": "Phê duyệt đăng nhập trên thiết bị khác"
            }

        # 4. Kiểm tra 2FA TOTP (Authenticator App)
        if (
            "enter_totp_code" in screen_text
            or "Authentication app" in unescaped
            or "authenticator" in unescaped.lower()
            or "totp" in screen_text.lower()
        ):
            return {
                "type": "2FA_AUTHENTICATOR",
                "target": "",
                "message": "Mã 2FA từ ứng dụng Authenticator (Google Authenticator / Duo)"
            }

        return {"type": "UNKNOWN", "target": "", "message": ""}

    def _get_otp(self, prompt_msg=None, prompt_label="Mã 2FA (Authenticator App): "):
        clean = self.two2fa.replace(" ", "").strip()
        if clean.isdigit() and len(clean) in (6, 8):
            return clean
        if clean:
            # 1. Ưu tiên lấy mã qua API 2fa.live (tránh lệch đồng hồ máy tính)
            try:
                r = requests.get(
                    f"https://2fa.live/tok/{clean}",
                    headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
                    timeout=10
                )
                if r.status_code == 200:
                    tok = r.json().get("token")
                    if tok and str(tok).strip().isdigit():
                        code = str(tok).strip()
                        self.log_cb("info", f"Tự động lấy mã 2FA từ 2fa.live: {code}")
                        return code
            except Exception as e:
                self.log_cb("warning", f"Không thể lấy mã từ 2fa.live ({e}), chuyển sang pyotp...")

            # 2. Dự phòng bằng pyotp
            try:
                code = pyotp.TOTP(clean).now()
                self.log_cb("info", f"Tự động tạo mã 2FA từ pyotp: {code}")
                return code
            except Exception:
                pass

        if not self.allow_prompt_otp:
            return ""

        if prompt_msg:
            self.log_cb("warning", prompt_msg)
        else:
            self.log_cb("warning", "Vui lòng nhập mã 2FA (6 chữ số từ ứng dụng Authenticator App): ")
        try:
            return self._prompt(prompt_label, "Nhập mã 2FA Authenticator")
        except Exception:
            return ""

    # ================== BƯỚC 1: SEND_LOGIN_REQUEST (ENTRY 3 TRONG HAR) ==================
    def send_login_request(self):
        self.log_cb("info", f"Gửi login request cho tài khoản: {self.username}")
        enc_pwd = FacebookPasswordEncryptor.encrypt(self.raw_password, session=self.session)

        # Toàn bộ client_input_params chuẩn sạch (không đính kèm profile máy cũ)
        client_input = {
            "blocked_uids": [],
            "aac": self.aac,
            "sim_phones": [],
            "aymh_accounts": [],
            "network_bssid": None,
            "secure_family_device_id": self.secure_family_device_id,
            "has_granted_read_contacts_permissions": 0,
            "auth_secure_device_id": "",
            "has_whatsapp_installed": 0,
            "si_device_param_network_info": NETWORK_INFO,
            "password": enc_pwd,
            "sso_token_map_json_string": "{}",
            "block_store_machine_id": None,
            "cloud_trust_token": None,
            "event_flow": "login_manual",
            "password_contains_non_ascii": "false",
            "sim_serials": [],
            "client_known_key_hash": "",
            "sso_accounts_auth_data": [],
            "encrypted_msisdn": "",
            "has_granted_read_phone_permissions": 0,
            "app_manager_id": "null",
            "should_show_nested_nta_from_aymh": 1,
            "device_id": self.device_id,
            "zero_balance_state": "init",
            "login_attempt_count": 1,
            "machine_id": self.machine_id,
            "flash_call_permission_status": {
                "READ_PHONE_STATE": "DENIED",
                "READ_CALL_LOG": "DENIED",
                "ANSWER_PHONE_CALLS": "DENIED"
            },
            "accounts_list": [],
            "gms_incoming_call_retriever_eligibility": "not_eligible",
            "family_device_id": self.family_device_id,
            "fb_ig_device_id": [],
            "device_emails": [],
            "try_num": 1,
            "lois_settings": {"lois_token": ""},
            "event_step": "home_page",
            "headers_infra_flow_id": self.headers_infra_flow_id,
            "openid_tokens": {},
            "contact_point": self.username
        }

        # Toàn bộ server_params hardcode 100% như Entry 3 trong HAR
        server_params = {
            "should_trigger_override_login_2fa_action": 0,
            "is_from_logged_out": 1,
            "should_trigger_override_login_success_action": 0,
            "login_credential_type": "none",
            "server_login_source": "login",
            "waterfall_id": self.waterfall_id,
            "two_step_login_type": "one_step_login",
            "login_source": "Login",
            "is_platform_login": 0,
            "pw_encryption_try_count": 1,
            "login_entry_point": "logged_out",
            "INTERNAL__latency_qpl_marker_id": 36707139,
            "is_from_aymh": 0,
            "offline_experiment_group": "caa_iteration_v6_perf_fb_2",
            "is_from_landing_page": 0,
            "left_nav_button_action": "BACK",
            "password_text_input_id": "4gcj8e:56",
            "is_from_empty_password": 0,
            "is_from_msplit_fallback": 0,
            "ar_event_source": "login_home_page",
            "username_text_input_id": "4gcj8e:55",
            "layered_homepage_experiment_group": None,
            "device_id": self.device_id,
            "login_surface": "login_home",
            "INTERNAL__latency_qpl_instance_id": 26932335800365,
            "reg_flow_source": "aymh_single_profile_native_integration_point",
            "is_caa_perf_enabled": 1,
            "credential_type": "password",
            "is_from_password_entry_page": 0,
            "caller": "gslr",
            "family_device_id": self.family_device_id,
            "is_from_assistive_id": 0,
            "access_flow_version": "pre_mt_behavior",
            "is_from_logged_in_switcher": 0
        }

        variables = {
            "params": {
                "params": json.dumps({
                    "params": json.dumps({
                        "client_input_params": client_input,
                        "server_params": server_params
                    })
                }),
                "bloks_versioning_id": "14d1c55d115409a68cfa6b14990df38004d4c8a1dd85e461d8d1db00d239e454",
                "app_id": "com.bloks.www.bloks.caa.login.async.send_login_request"
            },
            "scale": "1",
            "nt_context": NT_CONTEXT
        }

        form_data = {
            "generate_session_cookies": "1",
            "method": "post",
            "format": "json",
            "server_timestamps": "true",
            "locale": "en_US",
            "purpose": "fetch",
            "fb_api_req_friendly_name": "FbBloksActionRootQuery-com.bloks.www.bloks.caa.login.async.send_login_request",
            "fb_api_caller_class": "graphservice",
            "client_doc_id": DOC_ID_ACTION,
            "fb_api_client_context": '{"is_background":false}',
            "variables": json.dumps(variables),
            "fb_api_analytics_tags": '["GraphServices"]',
            "client_trace_id": str(uuid.uuid4())
        }

        self.session.headers["X-FB-Friendly-Name"] = form_data["fb_api_req_friendly_name"]
        resp = self.session.post(self.GRAPHQL_URL, data=form_data, timeout=30)
        res_text = resp.text

        session = self._extract_session(res_text)
        if session and session.get("access_token"):
            self.log_cb("success", "Đăng nhập thành công trực tiếp!")
            return "SUCCESS", session, res_text

        # 1. Kiểm tra sai thông tin đăng nhập thực sự từ Facebook
        if (
            "Invalid username or password" in res_text
            or "Incorrect Password" in res_text
            or "login_wrong_password" in res_text
            or "The password you entered is incorrect" in res_text
        ):
            self.log_cb("error", "Sai tài khoản hoặc mật khẩu (Invalid username or password)!")
            return "WRONG_PASSWORD", {"error": "Sai tài khoản hoặc mật khẩu (Invalid username or password)"}, res_text

        # 2. Xác thực mã gửi về Email (Check your email / Account Recovery Code)
        if (
            "Check your email" in res_text
            or "We sent a code to your email" in res_text
            or "CAA_ACCOUNT_RECOVERY_CODE_ENTRY" in res_text
            or "com.bloks.www.caa.ar.submit_code.async" in res_text
        ):
            context_data = self._extract_context_data(res_text)
            self.log_cb("warning", "Tài khoản yêu cầu mã xác nhận gửi về Email (Check your email)!")
            return "EMAIL_CODE_REQUIRED", {"context_data": context_data, "message": "Mã xác nhận đã gửi về Email của tài khoản."}, res_text

        # 3. Checkpoint
        if "checkpoint" in res_text.lower():
            self.log_cb("error", "Tài khoản bị Checkpoint!")
            return "CHECKPOINT", {"error": "Checkpoint"}, res_text

        # 4. Captcha
        if (
            "require_captcha" in res_text
            or "enter_text_captcha_code" in res_text
            or "error: require captcha pre authentication flow" in res_text
        ):
            context_data = self._extract_context_data(res_text)
            self.log_cb("warning", "Tài khoản yêu cầu xác thực Captcha!")
            return "CAPTCHA_REQUIRED", {"context_data": context_data}, res_text

        # 5. Xác minh bảo mật (Security Challenge: 2FA, Email code, SMS...)
        context_data = self._extract_context_data(res_text)
        if context_data and (
            "com.bloks.www.ap.two_step_verification" in res_text
            or "override_login_2fa_action" in res_text
        ):
            self.log_cb("warning", "Tài khoản yêu cầu xác minh bảo mật (Security Challenge)...")
            return "2FA_REQUIRED", {"context_data": context_data}, res_text

        # 6. Các thông báo lỗi khác từ server (dialog lỗi, login failed)
        if "login_other_error_dialog" in res_text or "login_failed" in res_text or "login_failure" in res_text:
            self.log_cb("error", "Đăng nhập thất bại (Server trả về dialog lỗi / login_failed)!")
            return "LOGIN_FAILED", {"error": "Đăng nhập thất bại (Server báo lỗi)"}, res_text

        return "ERROR", {"raw": res_text}, res_text

    # ================== BƯỚC 2: 2FA & SECURITY CHALLENGE ==================
    def handle_2fa(self, context_data: str, code: str = None):
        if not context_data:
            self.log_cb("error", "Không tìm thấy context_data cho phiên xác thực bảo mật!")
            return "ERROR", {"error": "Thiếu context_data cho xác thực"}

        # Phân biệt rõ loại thử thách:
        # - Flow A (Standard 2FA TOTP/SMS): context bắt đầu bằng "AW" và không có đuôi |aplc -> verify_code.async
        # - Flow B (Account Protection AP / Check your Email): context bắt đầu bằng "Ad" hoặc có |aplc -> AP Flow
        if context_data.startswith("AW") and "|aplc" not in context_data:
            return self._handle_standard_2fa(context_data, code=code)
        else:
            return self._handle_ap_2fa(context_data, code=code)

    def _call_standard_entrypoint(self, context_data: str):
        try:
            inner_params = json.dumps({
                "client_input_params": {
                    "machine_id": self.machine_id,
                    "device_id": self.device_id,
                    "cloud_trust_token": None,
                    "is_whatsapp_installed": False
                },
                "server_params": {
                    "two_step_verification_context": context_data,
                    "flow_source": "two_factor_login",
                    "machine_id": self.machine_id,
                    "device_id": self.device_id,
                    "should_fallback_to_sms": 0,
                    "family_device_id": self.family_device_id,
                    "INTERNAL_INFRA_screen_id": "a4c1wx:3"
                }
            })
            params_str = f"{{params:{inner_params},}}"
            v_entry = {
                "params": {
                    "params": params_str,
                    "bloks_versioning_id": "14d1c55d115409a68cfa6b14990df38004d4c8a1dd85e461d8d1db00d239e454",
                    "app_id": "com.bloks.www.two_step_verification.entrypoint"
                },
                "scale": "1",
                "use_native_entrypoint_for_stars_on_reels": True,
                "nt_context": NT_CONTEXT
            }
            form_entry = {
                "method": "post",
                "format": "json",
                "server_timestamps": "true",
                "locale": "en_US",
                "purpose": "fetch",
                "fb_api_req_friendly_name": "FbBloksAppRootQuery-com.bloks.www.two_step_verification.entrypoint",
                "fb_api_caller_class": "graphservice",
                "client_doc_id": DOC_ID_APP,
                "fb_api_client_context": '{"is_background":false}',
                "variables": json.dumps(v_entry),
                "fb_api_analytics_tags": '["GraphServices"]',
                "client_trace_id": str(uuid.uuid4())
            }
            self.session.headers["X-FB-Friendly-Name"] = form_entry["fb_api_req_friendly_name"]
            res_entry = self.session.post(self.GRAPHQL_URL, data=form_entry, timeout=30).text
            tokens = re.findall(r'(AW[A-Za-z0-9_-]{100,})', res_entry)
            if tokens:
                return tokens[0], res_entry
        except Exception as e:
            self.log_cb("warning", f"Không thể tải screen entrypoint: {e}")
            res_entry = ""
        return context_data, res_entry

    def _handle_standard_2fa(self, context_data: str, code: str = None):
        # 1. Gọi Entrypoint FB4A để kích hoạt screen và cập nhật session context
        active_context, res_entry = self._call_standard_entrypoint(context_data)

        # 2. Phân tích loại xác thực từ màn hình FB4A
        screen_info = self._analyze_challenge_screen(res_entry)
        challenge_type = screen_info["type"]

        if challenge_type == "EMAIL":
            self.log_cb("warning", "LOẠI XÁC MINH: MÃ GỬI VỀ EMAIL (Check your email)")
            if screen_info["target"]:
                self.log_cb("info", f"Email nhận mã: {screen_info['target']}")
            self.log_cb("info", "LƯU Ý: Đây là mã xác nhận gửi về Email, KHÔNG PHẢI mã 2FA Authenticator!")
            current_code = code
            if not current_code and self.allow_prompt_otp:
                current_code = self._prompt(f"Nhập mã xác nhận gửi về Email ({screen_info['target'] or 'Email'})", "Mã xác nhận Email")
            elif not current_code:
                return "EMAIL_CODE_REQUIRED", {"context_data": active_context, "message": "Yêu cầu mã Email (bỏ qua, không nhập OTP)"}
        elif challenge_type == "SMS":
            self.log_cb("warning", "LOẠI XÁC MINH: MÃ GỬI QUA TIN NHẮN SMS")
            if screen_info["target"]:
                self.log_cb("info", f"Số điện thoại nhận mã: {screen_info['target']}")
            self.log_cb("info", "LƯU Ý: Đây là mã OTP qua tin nhắn SMS, KHÔNG PHẢI mã 2FA Authenticator!")
            current_code = code
            if not current_code and self.allow_prompt_otp:
                current_code = self._prompt(f"Nhập mã xác nhận gửi qua tin nhắn SMS ({screen_info['target'] or 'SMS'})", "Mã xác nhận SMS")
            elif not current_code:
                return "SMS_CODE_REQUIRED", {"context_data": active_context, "message": "Yêu cầu mã SMS (bỏ qua, không nhập OTP)"}
        elif challenge_type == "DEVICE_APPROVAL":
            self.log_cb("warning", "LOẠI XÁC MINH: PHÊ DUYỆT ĐĂNG NHẬP TRÊN THIẾT BỊ KHÁC")
            self.log_cb("info", "Vui lòng mở Facebook trên máy/trình duyệt đã đăng nhập để bấm 'Phê duyệt' (Approve)!")
            current_code = code or ""
        elif challenge_type == "2FA_AUTHENTICATOR":
            self.log_cb("warning", "LOẠI XÁC MINH: MÃ 2FA TỪ AUTHENTICATOR APP (Google Authenticator / Duo)")
            current_code = code or self._get_otp(
                prompt_msg="Vui lòng nhập mã 2FA từ ứng dụng Authenticator App (Google Authenticator): ",
                prompt_label="Mã 2FA (Authenticator App): "
            )
            if not current_code:
                return "2FA_CODE_REQUIRED", {"context_data": active_context, "message": "Yêu cầu mã 2FA Authenticator nhưng không có key (bỏ qua, không nhập OTP)"}
        else:
            # Fallback khi chưa xác định được rõ: nếu tài khoản không cấu hình 2FA thì là Email/SMS
            if not self.two2fa:
                challenge_type = "EMAIL"
                self.log_cb("warning", "LOẠI XÁC MINH: MÃ XÁC NHẬN GỬI VỀ EMAIL (Check your email)")
                self.log_cb("info", "Tài khoản không bật 2FA Authenticator. Mã xác nhận được gửi về Email đăng ký.")
                current_code = code
                if not current_code and self.allow_prompt_otp:
                    current_code = self._prompt("Nhập mã xác nhận gửi về Email (6-8 chữ số)", "Mã xác nhận Email")
                elif not current_code:
                    return "EMAIL_CODE_REQUIRED", {"context_data": active_context, "message": "Yêu cầu mã xác minh Email (bỏ qua, không nhập OTP)"}
            else:
                challenge_type = "2FA_AUTHENTICATOR"
                self.log_cb("warning", "LOẠI XÁC MINH: MÃ 2FA TỪ AUTHENTICATOR APP (Google Authenticator / Duo)")
                current_code = code or self._get_otp(
                    prompt_msg="Vui lòng nhập mã 2FA từ ứng dụng Authenticator App (Google Authenticator): ",
                    prompt_label="Mã 2FA (Authenticator App): "
                )
                if not current_code:
                    return "2FA_CODE_REQUIRED", {"context_data": active_context, "message": "Yêu cầu mã 2FA Authenticator nhưng không có key (bỏ qua, không nhập OTP)"}

        max_attempts = 3
        for attempt in range(max_attempts):
            if not current_code and self.allow_prompt_otp:
                current_code = self._prompt(f"Vui lòng nhập mã xác nhận {challenge_type} ({attempt + 1}/{max_attempts})", f"Xác nhận {challenge_type}")

            if not current_code:
                return f"{challenge_type}_CODE_REQUIRED", {"context_data": active_context, "message": f"Yêu cầu mã {challenge_type} (bỏ qua, không nhập OTP)"}

            self.log_cb("info", f"Xác thực {challenge_type} với mã: {current_code}" + (f" (Lần thử {attempt + 1}/{max_attempts})" if attempt > 0 else ""))

            client_input = {
                "auth_secure_device_id": "",
                "block_store_machine_id": None,
                "code": str(current_code),
                "should_trust_device": 1,
                "family_device_id": self.family_device_id,
                "device_id": self.device_id,
                "cloud_trust_token": None,
                "network_bssid": None,
                "machine_id": self.machine_id
            }
            server_params = {
                "INTERNAL__latency_qpl_marker_id": 36707139,
                "device_id": None,
                "spectra_reg_login_data": None,
                "challenge": "totp",
                "INTERNAL__latency_qpl_instance_id": 130518416400274,
                "two_step_verification_context": active_context,
                "flow_source": "two_factor_login"
            }
            variables = {
                "params": {
                    "params": json.dumps({
                        "params": json.dumps({
                            "client_input_params": client_input,
                            "server_params": server_params
                        })
                    }),
                    "bloks_versioning_id": "14d1c55d115409a68cfa6b14990df38004d4c8a1dd85e461d8d1db00d239e454",
                    "app_id": "com.bloks.www.two_step_verification.verify_code.async"
                },
                "scale": "1",
                "nt_context": NT_CONTEXT
            }

            form = {
                "generate_session_cookies": "1",
                "method": "post",
                "format": "json",
                "server_timestamps": "true",
                "locale": "en_US",
                "purpose": "fetch",
                "fb_api_req_friendly_name": "FbBloksActionRootQuery-com.bloks.www.two_step_verification.verify_code.async",
                "fb_api_caller_class": "graphservice",
                "client_doc_id": DOC_ID_ACTION,
                "fb_api_client_context": '{"is_background":false}',
                "variables": json.dumps(variables),
                "fb_api_analytics_tags": '["GraphServices"]',
                "client_trace_id": str(uuid.uuid4())
            }
            self.session.headers["X-FB-Friendly-Name"] = form["fb_api_req_friendly_name"]
            res = self.session.post(self.GRAPHQL_URL, data=form, timeout=30).text

            session = self._extract_session(res)
            if session and session.get("access_token"):
                self.log_cb("success", "Xác thực 2FA TOTP thành công!")
                return "SUCCESS", session

            # Nếu Facebook chuyển tiếp sang AP Flow
            next_ctx = self._extract_context_data(res)
            if next_ctx and ("two_step_verification" in res or "code_entry" in res):
                return self._handle_ap_2fa(next_ctx)

            if next_ctx:
                active_context = next_ctx

            if "doesn’t work" in res or "doesn't work" in res or "(dq8" in res or "invalid_code" in res.lower():
                self.log_cb("error", f"Mã 2FA '{current_code}' không chính xác hoặc đã hết hạn!")
                self.log_cb("warning", "Mẹo: Bạn có thể mở ứng dụng Facebook trên điện thoại/trình duyệt để bấm 'Phê duyệt', hoặc nhập mã mới:")
                if attempt < max_attempts - 1 and self.allow_prompt_otp:
                    current_code = self._prompt(f"Nhập mã 2FA từ ứng dụng Authenticator hoặc mã dự phòng (còn {max_attempts - 1 - attempt} lần thử)", "Nhập mã 2FA")
                    if current_code:
                        continue
                return "INVALID_2FA", {"error": "Mã 2FA không chính xác sau nhiều lần thử"}

            self.log_cb("error", f"Xác thực 2FA thất bại: {res[:200]}")
            return "ERROR", {"raw": res}

        return "INVALID_2FA", {"error": "Mã 2FA không chính xác"}

    def _handle_ap_2fa(self, context_data: str, code: str = None):
        # --- 2.1: Entrypoint Async (Entry 64) ---
        v64 = {
            "params": {
                "params": json.dumps({
                    "params": json.dumps({
                        "client_input_params": {
                            "auth_secure_device_id": "",
                            "accounts_list": [],
                            "has_whatsapp_installed": 0,
                            "family_device_id": self.family_device_id,
                            "machine_id": self.machine_id
                        },
                        "server_params": {
                            "use_open_instead_of_push": 0,
                            "context_data": context_data,
                            "INTERNAL__latency_qpl_marker_id": 36707139,
                            "INTERNAL__latency_qpl_instance_id": 28419857500001,
                            "device_id": self.device_id,
                            "use_close_instead_of_back": 0
                        }
                    })
                }),
                "bloks_versioning_id": "14d1c55d115409a68cfa6b14990df38004d4c8a1dd85e461d8d1db00d239e454",
                "app_id": "com.bloks.www.ap.two_step_verification.entrypoint_async"
            },
            "scale": "1",
            "nt_context": NT_CONTEXT
        }

        form64 = {
            "method": "post",
            "format": "json",
            "server_timestamps": "true",
            "locale": "en_US",
            "purpose": "fetch",
            "fb_api_req_friendly_name": "FbBloksActionRootQuery-com.bloks.www.ap.two_step_verification.entrypoint_async",
            "fb_api_caller_class": "graphservice",
            "client_doc_id": DOC_ID_ACTION,
            "fb_api_client_context": '{"is_background":false}',
            "variables": json.dumps(v64),
            "fb_api_analytics_tags": '["GraphServices"]',
            "client_trace_id": str(uuid.uuid4())
        }
        self.session.headers["X-FB-Friendly-Name"] = form64["fb_api_req_friendly_name"]
        res64 = self.session.post(self.GRAPHQL_URL, data=form64, timeout=30).text
        with open("res64_debug.json", "w", encoding="utf-8") as f:
            f.write(res64)

        # Nếu res64 bị lỗi tạm thời từ server, thử gửi lại với trace ID mới
        if "errors" in res64 and ("fb_bloks_action\":null" in res64 or "field_exception" in res64):
            time.sleep(1)
            form64["client_trace_id"] = str(uuid.uuid4())
            res64 = self.session.post(self.GRAPHQL_URL, data=form64, timeout=30).text
            with open("res64_debug.json", "w", encoding="utf-8") as f:
                f.write(res64)

        context_data_2 = self._extract_context_data(res64) or context_data

        if not context_data_2:
            self.log_cb("error", "Không lấy được context_data sau bước entrypoint_async!")
            return "ERROR", {"error": "Thiếu context_data tại bước 2.2"}

        # --- 2.2: Code Entry App Root Query (Entry 65) ---
        inner_entry65 = (
            '{params:{"client_input_params":{"aac":"' + (self.aac or "") + '"},'
            '"server_params":{"context_data":"' + str(context_data_2) + '",'
            '"show_close_button":0,"device_id":"' + self.device_id + '",'
            '"INTERNAL_INFRA_screen_id":"generic_code_entry","is_dismissable":1}},}'
        )
        v65 = {
            "params": {
                "params": inner_entry65,
                "bloks_versioning_id": "14d1c55d115409a68cfa6b14990df38004d4c8a1dd85e461d8d1db00d239e454",
                "app_id": "com.bloks.www.ap.two_step_verification.code_entry"
            },
            "scale": "1",
            "use_native_entrypoint_for_stars_on_reels": True,
            "nt_context": NT_CONTEXT
        }

        form65 = {
            "method": "post",
            "format": "json",
            "server_timestamps": "true",
            "locale": "en_US",
            "purpose": "fetch",
            "fb_api_req_friendly_name": "FbBloksAppRootQuery-com.bloks.www.ap.two_step_verification.code_entry",
            "fb_api_caller_class": "graphservice",
            "client_doc_id": DOC_ID_APP,
            "fb_api_client_context": '{"is_background":false}',
            "variables": json.dumps(v65),
            "fb_api_analytics_tags": '["surfaces.fb.GraphServiceEmitter","GraphServices"]',
            "client_trace_id": str(uuid.uuid4())
        }
        self.session.headers["X-FB-Friendly-Name"] = form65["fb_api_req_friendly_name"]
        res65 = self.session.post(self.GRAPHQL_URL, data=form65, timeout=30).text
        with open("res65_debug.json", "w", encoding="utf-8") as f:
            f.write(res65)
        context_data_3 = self._extract_context_data(res65) or context_data_2

        # --- PHÂN BIỆT RÕ LOẠI THỬ THÁCH (EMAIL / SMS / AUTHENTICATOR APP 2FA) ---
        screen_info = self._analyze_challenge_screen(res65)
        if screen_info["type"] == "UNKNOWN":
            screen_info = self._analyze_challenge_screen(res64)

        challenge_type = screen_info["type"]
        if challenge_type == "EMAIL":
            self.log_cb("warning", "LOẠI XÁC MINH: MÃ GỬI VỀ EMAIL (Check your email)")
            if screen_info["target"]:
                self.log_cb("info", f"Email nhận mã: {screen_info['target']}")
            self.log_cb("info", "LƯU Ý: Đây là mã xác nhận gửi về Email, KHÔNG PHẢI mã 2FA Authenticator!")
            submit_code = code
            if not submit_code and self.allow_prompt_otp:
                submit_code = self._prompt(f"Nhập mã xác nhận Facebook gửi về Email ({screen_info['target'] or 'Email'})", "Mã xác nhận Email")
            elif not submit_code:
                return "EMAIL_CODE_REQUIRED", {"context_data": context_data_3, "message": "Yêu cầu mã Email (bỏ qua, không nhập OTP)"}
        elif challenge_type == "SMS":
            self.log_cb("warning", "LOẠI XÁC MINH: MÃ GỬI QUA TIN NHẮN SMS")
            if screen_info["target"]:
                self.log_cb("info", f"Số điện thoại nhận mã: {screen_info['target']}")
            self.log_cb("info", "LƯU Ý: Đây là mã OTP qua tin nhắn SMS, KHÔNG PHẢI mã 2FA Authenticator!")
            submit_code = code
            if not submit_code and self.allow_prompt_otp:
                submit_code = self._prompt(f"Nhập mã xác nhận Facebook gửi qua tin nhắn SMS ({screen_info['target'] or 'SMS'})", "Mã xác nhận SMS")
            elif not submit_code:
                return "SMS_CODE_REQUIRED", {"context_data": context_data_3, "message": "Yêu cầu mã SMS (bỏ qua, không nhập OTP)"}
        elif challenge_type == "DEVICE_APPROVAL":
            self.log_cb("warning", "LOẠI XÁC MINH: PHÊ DUYỆT ĐĂNG NHẬP TRÊN THIẾT BỊ KHÁC")
            self.log_cb("info", "Vui lòng mở Facebook trên máy/trình duyệt đã đăng nhập để bấm 'Phê duyệt' (Approve)!")
            submit_code = code or ""
        elif challenge_type == "2FA_AUTHENTICATOR":
            self.log_cb("warning", "LOẠI XÁC MINH: MÃ 2FA TỪ AUTHENTICATOR APP (Google Authenticator / Duo)")
            submit_code = code or self._get_otp(
                prompt_msg="Vui lòng nhập mã 2FA từ ứng dụng Authenticator App (Google Authenticator): ",
                prompt_label="Mã 2FA (Authenticator App): "
            )
            if not submit_code:
                return "2FA_CODE_REQUIRED", {"context_data": context_data_3, "message": "Yêu cầu mã 2FA Authenticator nhưng không có key (bỏ qua, không nhập OTP)"}
        else:
            # Fallback khi chưa parse được: nếu tài khoản không cấu hình 2FA thì là Email/SMS
            if not self.two2fa:
                challenge_type = "EMAIL"
                self.log_cb("warning", "LOẠI XÁC MINH: MÃ XÁC NHẬN GỬI VỀ EMAIL (Check your email)")
                self.log_cb("info", "Tài khoản không bật 2FA Authenticator. Facebook gửi mã xác nhận về Email đăng ký.")
                submit_code = code
                if not submit_code and self.allow_prompt_otp:
                    submit_code = self._prompt("Nhập mã xác nhận Facebook gửi về Email (6-8 chữ số)", "Mã xác nhận Email")
                elif not submit_code:
                    return "EMAIL_CODE_REQUIRED", {"context_data": context_data_3, "message": "Yêu cầu mã xác minh Email (bỏ qua, không nhập OTP)"}
            else:
                challenge_type = "2FA_AUTHENTICATOR"
                self.log_cb("warning", "LOẠI XÁC MINH: MÃ 2FA TỪ AUTHENTICATOR APP (Google Authenticator / Duo)")
                submit_code = code or self._get_otp(
                    prompt_msg="Vui lòng nhập mã 2FA từ ứng dụng Authenticator App (Google Authenticator): ",
                    prompt_label="Mã 2FA (Authenticator App): "
                )
                if not submit_code:
                    return "2FA_CODE_REQUIRED", {"context_data": context_data_3, "message": "Yêu cầu mã 2FA Authenticator nhưng không có key (bỏ qua, không nhập OTP)"}

        max_attempts = 3
        current_ctx = context_data_3
        for attempt in range(max_attempts):
            if not submit_code and self.allow_prompt_otp:
                prompt_txt = f"Nhập mã xác nhận {challenge_type} ({attempt + 1}/{max_attempts})"
                submit_code = self._prompt(prompt_txt, f"Xác nhận {challenge_type}")

            if not submit_code:
                return f"{challenge_type}_CODE_REQUIRED", {"context_data": current_ctx, "message": f"Yêu cầu mã {challenge_type} (bỏ qua, không nhập OTP)"}

            self.log_cb("info", f"Gửi mã xác thực ({challenge_type}): {submit_code}" + (f" (Lần thử {attempt + 1}/{max_attempts})" if attempt > 0 else ""))

            # --- 2.3: Code Entry Async Submit OTP (Entry 67) ---
            v67 = {
                "params": {
                    "params": json.dumps({
                        "params": json.dumps({
                            "client_input_params": {
                                "auth_secure_device_id": "",
                                "aac": self.aac or "",
                                "code": str(submit_code),
                                "family_device_id": self.family_device_id,
                                "device_id": self.device_id,
                                "machine_id": self.machine_id
                            },
                            "server_params": {
                                "context_data": current_ctx,
                                "INTERNAL__latency_qpl_marker_id": 36707139,
                                "INTERNAL__latency_qpl_instance_id": 28434267100316,
                                "device_id": self.device_id
                            }
                        })
                    }),
                    "bloks_versioning_id": "14d1c55d115409a68cfa6b14990df38004d4c8a1dd85e461d8d1db00d239e454",
                    "app_id": "com.bloks.www.ap.two_step_verification.code_entry_async"
                },
                "scale": "1",
                "nt_context": NT_CONTEXT
            }

            form67 = {
                "generate_session_cookies": "1",
                "method": "post",
                "format": "json",
                "server_timestamps": "true",
                "locale": "en_US",
                "purpose": "fetch",
                "fb_api_req_friendly_name": "FbBloksActionRootQuery-com.bloks.www.ap.two_step_verification.code_entry_async",
                "fb_api_caller_class": "graphservice",
                "client_doc_id": DOC_ID_ACTION,
                "fb_api_client_context": '{"is_background":false}',
                "variables": json.dumps(v67),
                "fb_api_analytics_tags": '["GraphServices"]',
                "client_trace_id": str(uuid.uuid4())
            }
            self.session.headers["X-FB-Friendly-Name"] = form67["fb_api_req_friendly_name"]
            res67 = self.session.post(self.GRAPHQL_URL, data=form67, timeout=30).text
            with open("res67_debug.json", "w", encoding="utf-8") as f:
                f.write(res67)

            session = self._extract_session(res67)
            if session and session.get("access_token"):
                self.log_cb("success", f"Xác thực {challenge_type} thành công!")
                return "SUCCESS", session

            next_ctx = self._extract_context_data(res67)
            if next_ctx:
                current_ctx = next_ctx

            if "doesn’t work" in res67 or "doesn't work" in res67 or "(dq8" in res67 or "invalid_code" in res67.lower():
                self.log_cb("error", f"Mã xác thực {challenge_type} '{submit_code}' không chính xác hoặc đã hết hạn!")
                if attempt < max_attempts - 1 and self.allow_prompt_otp:
                    submit_code = self._prompt(f"Nhập lại mã {challenge_type} (còn {max_attempts - 1 - attempt} lần thử)", f"Nhập lại {challenge_type}")
                    if submit_code:
                        continue
                err_label = f"Mã xác thực {challenge_type} không chính xác sau nhiều lần thử"
                return f"INVALID_{challenge_type}_CODE", {"error": err_label}

            self.log_cb("error", f"Xác thực {challenge_type} thất bại: {res67[:200]}")
            return "ERROR", {"raw": res67}

        return "INVALID_2FA", {"error": "Mã xác thực không chính xác"}

    # ================== OCR CAPTCHA SOLVER ==================
    def _solve_captcha_ocr(self, captcha_path: str):
        """
        Quét Captcha bằng OCR tự động 100%, không cần người dùng nhập tay.
        Facebook Captcha luôn gồm 6 chữ số (0-9).
        Áp dụng thuật toán:
        1. Xóa cánh nhiễu bên phải (x > 215)
        2. Hàn vết cắt trắng ngang qua thân chữ (Vertical Bridging)
        3. Kết hợp ddddocr + RapidOCR đa tỉ lệ
        4. Chuyển đổi các ký tự chữ cái bị nhận diện nhầm sang số (B->8, P->1, v.v.)
        """
        LETTER_MAP = {
            'B': '8', 'b': '6', 'O': '0', 'o': '0', 'Q': '0', 'D': '0',
            'I': '1', 'l': '1', 'i': '1', 'L': '1', 't': '1', 'P': '1', 'f': '1', 'j': '1',
            'Z': '2', 'z': '2', 'E': '3', 'e': '3',
            'A': '4', 'a': '4', 'h': '4', 'H': '4', 'X': '4', 'x': '4', 'm': '4', 'M': '4', 'n': '4', 'N': '4', '玉': '4',
            'S': '5', 's': '5',
            'G': '6',
            'T': '7', 'J': '7', 'j': '7', 'Y': '7', 'y': '7', 'V': '7', 'v': '7', 'F': '7',
            'R': '8', 'r': '8', 'w': '8', 'W': '8',
            'q': '9', 'g': '9',
            'C': '0', 'c': '0', 'U': '0', 'u': '0',
            '一': '1', '二': '2', '三': '3', '四': '4', '五': '5', '六': '6', '七': '7', '八': '8', '九': '9', '零': '0',
            '日': '0', '口': '0', '田': '0', '白': '0', '中': '0',
            '土': '1', '工': '1', '王': '1', '十': '1', '丁': '1',
            '乙': '2', '己': '2', '<': '2',
            '弓': '3',
            '刀': '7', '力': '7', '方': '7', '万': '7',
            '双': '8', '昌': '8', '吕': '8', '只': '8',
            '句': '9', '匀': '9'
        }

        def to_digits(s, is_tail=False):
            res = []
            for i, c in enumerate(s):
                if c in ('K', 'k'):
                    res.append('2' if (is_tail or i == len(s) - 1) else '5')
                elif c in LETTER_MAP:
                    mapped = LETTER_MAP[c]
                    if mapped:
                        res.append(mapped)
                elif c.isdigit():
                    res.append(c)
            return ''.join(res)

        try:
            import cv2
            import numpy as np
            from collections import Counter
            if not os.path.exists(captcha_path):
                return ""
            img = cv2.imread(captcha_path, cv2.IMREAD_GRAYSCALE)
            img_bgr = cv2.imread(captcha_path)
            if img is None:
                return ""
            h, w = img.shape

            # Tiền xử lý: Xóa cánh nhiễu rìa phải (x > 222)
            img_clean = img.copy()
            if w > 222:
                img_clean[:, 222:] = 255
            img_bgr_clean = img_bgr.copy() if img_bgr is not None else cv2.cvtColor(img_clean, cv2.COLOR_GRAY2BGR)
            if w > 222:
                img_bgr_clean[:, 222:] = 255

            candidates_6 = []
            candidates_5 = []
            all_candidates = []

            # 1. Chạy RapidOCR (chính xác cao với chuỗi số và phân biệt 4 vs 7)
            try:
                from rapidocr_onnxruntime import RapidOCR
                if not hasattr(self, "_rapid_engine") or self._rapid_engine is None:
                    self._rapid_engine = RapidOCR()

                # a) Nhận diện trực tiếp không cần detection trên strip ký tự 0..222
                crop_strip = img_bgr_clean[:, 0:min(w, 222)]
                r_nodet, _ = self._rapid_engine(crop_strip, use_det=False)
                if r_nodet and r_nodet[0]:
                    d = to_digits(r_nodet[0][0])
                    if len(d) == 6:
                        candidates_6.extend([d] * 3)
                    elif len(d) == 5:
                        candidates_5.append(d)

                # b) Nhận diện với DBNet detection trên ảnh đã clean
                r_det, _ = self._rapid_engine(img_bgr_clean)
                if r_det:
                    d = to_digits(''.join([item[1] for item in r_det]))
                    if len(d) == 6:
                        candidates_6.extend([d] * 3)
                    elif len(d) == 5:
                        candidates_5.append(d)

                # c) Nhận diện trên ảnh median blur (lọc bớt đường gạch chéo mỏng)
                med_bgr = cv2.medianBlur(img_bgr_clean, 3)
                r_med, _ = self._rapid_engine(med_bgr)
                if r_med:
                    d = to_digits(''.join([item[1] for item in r_med]))
                    if len(d) == 6:
                        candidates_6.extend([d] * 3)
                    elif len(d) == 5:
                        candidates_5.append(d)
            except Exception:
                pass

            # 2. Khởi tạo 3 models ddddocr (std, beta, old) nếu có
            engines = []
            try:
                import ddddocr
                if not hasattr(self, "_ddddocr_engine"):
                    self._ddddocr_engine = ddddocr.DdddOcr(show_ad=False)
                if not hasattr(self, "_ddddocr_beta"):
                    self._ddddocr_beta = ddddocr.DdddOcr(beta=True, show_ad=False)
                if not hasattr(self, "_ddddocr_old"):
                    self._ddddocr_old = ddddocr.DdddOcr(old=True, show_ad=False)
                engines = [self._ddddocr_engine, self._ddddocr_beta, self._ddddocr_old]
            except Exception:
                pass

            if engines:
                image_variants = [
                    img,
                    img_clean,
                    cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(img_clean),
                    cv2.medianBlur(img_clean, 3),
                    cv2.erode(img_clean, cv2.getStructuringElement(cv2.MORPH_RECT, (2, 2)), iterations=1)
                ]

                for im in image_variants:
                    _, enc = cv2.imencode('.png', im)
                    b_data = enc.tobytes()
                    for eng in engines:
                        try:
                            raw = eng.classification(b_data)
                            dig = to_digits(raw)
                            if dig:
                                all_candidates.append(dig)
                                if len(dig) == 6:
                                    candidates_6.append(dig)
                                elif len(dig) == 5:
                                    candidates_5.append(dig)
                        except Exception:
                            pass

            # 3. Khôi phục trường hợp 5 chữ số
            if candidates_5 and len(set(candidates_6)) < 2:
                c5 = Counter(candidates_5).most_common(1)[0][0]
                s5_crop = img_clean[:, 160:min(w, 222)]
                ink5 = (s5_crop < 160).sum()
                if ink5 > 80:
                    padded5 = cv2.copyMakeBorder(s5_crop, 15, 15, 20, 20, cv2.BORDER_CONSTANT, value=255)
                    b5 = cv2.imencode('.png', padded5)[1].tobytes()
                    d5 = None
                    try:
                        if hasattr(self, "_ddddocr_beta") and self._ddddocr_beta:
                            d5 = to_digits(self._ddddocr_beta.classification(b5), is_tail=True)
                        if (not d5 or not d5[-1].isdigit()) and hasattr(self, "_ddddocr_engine") and self._ddddocr_engine:
                            d5 = to_digits(self._ddddocr_engine.classification(b5), is_tail=True)
                    except Exception:
                        pass
                    tail_char = d5[-1] if (d5 and d5[-1].isdigit()) else '1'
                    candidates_6.extend([c5 + tail_char] * 3)
                elif '1' in c5:
                    idx = c5.find('1')
                    expanded = c5[:idx] + '1' + c5[idx:]
                    candidates_6.extend([expanded] * 2)

            # 4. Thuật toán Consensus / Bỏ phiếu đa số
            if candidates_6:
                counts = Counter(candidates_6)
                best, num = counts.most_common(1)[0]
                if num >= 2 or len(counts) == 1:
                    return best

                # Bỏ phiếu từng vị trí nếu phân tán
                best_list = []
                for pos in range(6):
                    ch = Counter([c[pos] for c in candidates_6]).most_common(1)[0][0]
                    best_list.append(ch)
                return ''.join(best_list)

            # Fallback nếu chỉ có chuỗi 5 chữ số
            if candidates_5:
                c5 = Counter(candidates_5).most_common(1)[0][0]
                if '1' in c5:
                    idx = c5.find('1')
                    return c5[:idx] + '1' + c5[idx:]
                return c5 + '0'

            # Fallback nếu không có chuỗi nào đủ 6 số: lấy ứng viên dài nhất
            if all_candidates:
                all_candidates.sort(key=lambda s: len(s), reverse=True)
                longest = all_candidates[0]
                if len(longest) >= 6:
                    return longest[:6]
                if longest:
                    return longest
                return ""

            return ""

        except Exception as e:
            self.log_cb("warning", f"Lỗi OCR Captcha: {e}")

        return ""

    @staticmethod
    def _extract_captcha_image_url(text: str):
        if not text:
            return None
        import re
        clean = text.replace(r'\/', '/').replace('\\', '')
        m = re.search(r'https://[^"\'\s\)]+captcha/tfbimage/[^"\'\s\)]+', clean)
        if m:
            return m.group(0).rstrip('"\'')
        return None

    @staticmethod
    def _extract_persist_data(text: str):
        if not text:
            return ""
        import re
        m_p = re.search(r'captcha_persist_data=([A-Za-z0-9_-]+)', text)
        if m_p:
            return m_p.group(1)
        m_p2 = re.search(r'\"(AZ[A-Za-z0-9_-]{50,})\"', text)
        if m_p2:
            return m_p2.group(1)
        return ""

    # ================== BƯỚC 3: TEXT CAPTCHA (ENTRY 5 & 8 TRONG HAR) ==================
    def handle_captcha(self, context_data: str, captcha_code: str = None, direct_img_url: str = None, direct_persist_data: str = None):
        if not context_data:
            self.log_cb("error", "Không tìm thấy context_data cho xác thực Captcha!")
            return "ERROR", {"error": "Thiếu context_data cho Captcha"}

        img_url = direct_img_url
        persist_data = direct_persist_data or ""

        # 3.1: Nếu chưa có sẵn URL ảnh từ phiên trước, gọi Entry 5 để lấy
        if not img_url:
            self.log_cb("info", "Đang tải thử thách Captcha từ Facebook...")
            v5 = {
                "params": {
                    "params": '{params:{"client_input_params":{"device_id":"' + self.device_id + '","cloud_trust_token":null,"machine_id":"' + self.machine_id + '"},"server_params":{"should_fallback_to_sms":0,"device_id":"' + self.device_id + '","INTERNAL_INFRA_screen_id":"4ie264:1","machine_id":"' + self.machine_id + '","two_step_verification_context":"' + context_data + '","flow_source":"pre_authentication"}},}',
                    "bloks_versioning_id": "14d1c55d115409a68cfa6b14990df38004d4c8a1dd85e461d8d1db00d239e454",
                    "app_id": "com.bloks.www.two_step_verification.enter_text_captcha_code"
                },
                "scale": "1",
                "use_native_entrypoint_for_stars_on_reels": True,
                "nt_context": NT_CONTEXT
            }
            form5 = {
                "method": "post",
                "format": "json",
                "server_timestamps": "true",
                "locale": "en_US",
                "purpose": "fetch",
                "fb_api_req_friendly_name": "FbBloksAppRootQuery-com.bloks.www.two_step_verification.enter_text_captcha_code",
                "fb_api_caller_class": "graphservice",
                "client_doc_id": DOC_ID_APP,
                "fb_api_client_context": '{"is_background":false}',
                "variables": json.dumps(v5),
                "fb_api_analytics_tags": '["surfaces.fb.GraphServiceEmitter","GraphServices"]',
                "client_trace_id": str(uuid.uuid4())
            }
            self.session.headers["X-FB-Friendly-Name"] = form5["fb_api_req_friendly_name"]
            res5 = self.session.post(self.GRAPHQL_URL, data=form5, timeout=30).text

            img_url = self._extract_captcha_image_url(res5)
            persist_data = self._extract_persist_data(res5)

        if not img_url:
            self.log_cb("error", "Không thể lấy URL ảnh Captcha từ Facebook!")
            return "CAPTCHA_ERROR", {"error": "Không thể lấy URL ảnh Captcha", "context_data": context_data}

        # Tải ảnh Captcha lưu ra file
        captcha_path = os.path.join(os.getcwd(), "captcha.png")
        try:
            self.session.headers["X-FB-Friendly-Name"] = "image"
            img_res = self.session.get(img_url, timeout=15)
            if img_res.status_code == 200:
                with open(captcha_path, "wb") as f_img:
                    f_img.write(img_res.content)
                self.log_cb("warning", f"Đã lưu ảnh Captcha vào '{captcha_path}'")
                # Lưu bản sao vào thư mục captchas để làm dataset huấn luyện
                try:
                    captchas_dir = os.path.join(os.getcwd(), "captchas")
                    os.makedirs(captchas_dir, exist_ok=True)
                    backup_name = f"captcha_{int(time.time())}_{random.randint(100, 999)}.png"
                    with open(os.path.join(captchas_dir, backup_name), "wb") as f_b:
                        f_b.write(img_res.content)
                except Exception:
                    pass
        except Exception as e:
            self.log_cb("warning", f"Lỗi tải ảnh Captcha: {e}")

        if not captcha_code:
            self.log_cb("warning", f"Link ảnh Captcha: {img_url}")
            captcha_code = self._solve_captcha_ocr(captcha_path)
            if not captcha_code:
                self.log_cb("warning", "OCR Captcha chưa sẵn sàng (thiếu ddddocr/rapidocr) hoặc không đọc được — không gửi 000000.")
                return "CAPTCHA_REQUIRED", {"error": "OCR không đọc được captcha (thiếu dependency)", "context_data": context_data, "direct_img_url": img_url, "direct_persist_data": persist_data}
            self.log_cb("success", f"Tự động giải Captcha bằng OCR (100% tự động): {captcha_code}")

        self.log_cb("info", f"Gửi mã giải Captcha: {captcha_code}")

        # 3.2: Gửi Entry 8 (login.async.text_captcha)
        v8 = {
            "params": {
                "params": json.dumps({
                    "params": json.dumps({
                        "client_input_params": {
                            "auth_secure_device_id": "",
                            "block_store_machine_id": None,
                            "family_device_id": self.family_device_id,
                            "device_id": self.device_id,
                            "cloud_trust_token": None,
                            "network_bssid": None,
                            "captcha_response": str(captcha_code),
                            "machine_id": self.machine_id,
                            "persist_data": persist_data
                        },
                        "server_params": {
                            "INTERNAL__latency_qpl_marker_id": 36707139,
                            "device_id": self.device_id,
                            "spectra_reg_login_data": None,
                            "machine_id": self.machine_id,
                            "INTERNAL__latency_qpl_instance_id": 27276495300223,
                            "two_step_verification_context": context_data,
                            "flow_source": "pre_authentication"
                        }
                    })
                }),
                "bloks_versioning_id": "14d1c55d115409a68cfa6b14990df38004d4c8a1dd85e461d8d1db00d239e454",
                "app_id": "com.bloks.www.two_step_verification.login.async.text_captcha"
            },
            "scale": "1",
            "nt_context": NT_CONTEXT
        }

        form8 = {
            "generate_session_cookies": "1",
            "method": "post",
            "format": "json",
            "server_timestamps": "true",
            "locale": "en_US",
            "purpose": "fetch",
            "fb_api_req_friendly_name": "FbBloksActionRootQuery-com.bloks.www.two_step_verification.login.async.text_captcha",
            "fb_api_caller_class": "graphservice",
            "client_doc_id": DOC_ID_ACTION,
            "fb_api_client_context": '{"is_background":false}',
            "variables": json.dumps(v8),
            "fb_api_analytics_tags": '["GraphServices"]',
            "client_trace_id": str(uuid.uuid4())
        }
        self.session.headers["X-FB-Friendly-Name"] = form8["fb_api_req_friendly_name"]
        res8 = self.session.post(self.GRAPHQL_URL, data=form8, timeout=30).text
        try:
            with open("res8_live_debug.json", "w", encoding="utf-8") as f_dbg:
                f_dbg.write(res8)
        except Exception:
            pass

        session = self._extract_session(res8)
        if session and session.get("access_token"):
            self.log_cb("success", "Vượt Captcha & Đăng nhập thành công!")
            return "SUCCESS", session

        next_ctx = self._extract_context_data(res8)

        # 1. Kiểm tra nếu đã vượt Captcha thành công và tài khoản chuyển sang bước 2FA hoặc Email
        if "CAA_ACCOUNT_RECOVERY_CODE_ENTRY" in res8 or "submit_code.async" in res8 or "Check your email" in res8:
            self.log_cb("success", "Vượt Captcha thành công! Tài khoản yêu cầu mã Email.")
            return "EMAIL_CODE_REQUIRED", {"context_data": next_ctx or context_data, "message": "Captcha vượt qua thành công, tài khoản yêu cầu mã Email."}

        if next_ctx and (
            "entrypoint_async" in res8
            or "override_login_2fa_action" in res8
            or "code_entry" in res8
            or "two_step_verification.entrypoint" in res8
        ):
            self.log_cb("success", "Vượt Captcha thành công! Tài khoản yêu cầu 2FA.")
            return "2FA_REQUIRED", {"context_data": next_ctx or context_data, "message": "Captcha vượt qua thành công, tài khoản yêu cầu 2FA."}

        # 2. Kiểm tra nếu vẫn còn lỗi Captcha (Facebook yêu cầu nhập lại captcha)
        if (
            "enter_text_captcha_code" in res8
            or "require_captcha" in res8
            or "captcha_persist_data" in res8
            or "captcha_image_url" in res8
        ):
            new_img_url = self._extract_captcha_image_url(res8)
            new_persist = self._extract_persist_data(res8)

            self.log_cb("error", "Mã Captcha không chính xác (Facebook yêu cầu nhập lại)!")
            return "CAPTCHA_WRONG", {
                "error": "Mã Captcha không chính xác",
                "context_data": next_ctx or context_data,
                "direct_img_url": new_img_url,
                "direct_persist_data": new_persist
            }

        # 3. Kiểm tra sai mật khẩu
        if (
            "Invalid username or password" in res8
            or "Incorrect Password" in res8
            or "login_wrong_password" in res8
            or "The password you entered is incorrect" in res8
        ):
            self.log_cb("error", "Sai tài khoản hoặc mật khẩu!")
            return "WRONG_PASSWORD", {"error": "Sai tài khoản hoặc mật khẩu"}

        return "PROCESSED", {"raw": res8}

    # ================== BƯỚC 3.5: XÁC MINH MÃ EMAIL (CHECK YOUR EMAIL) ==================
    def handle_email_code(self, context_data: str, code: str = None):
        if not code:
            if not self.allow_prompt_otp:
                return "EMAIL_CODE_REQUIRED", {"error": "Yêu cầu mã Email (bỏ qua, không nhập OTP)"}
            self.log_cb("warning", "Vui lòng nhập mã xác nhận 6-8 chữ số được gửi tới Email của tài khoản: ")
            code = self._prompt("Mã xác nhận Email", "Xác minh Email")
        if not code:
            self.log_cb("warning", "Không có mã xác nhận Email hoặc người dùng đã hủy.")
            return "EMAIL_CODE_CANCELLED", {"error": "Hủy nhập mã Email"}
        self.log_cb("info", f"Gửi mã xác nhận Email: {code}")

        client_input = {
            "machine_id": self.machine_id,
            "cloud_trust_token": None,
            "block_store_machine_id": None,
            "access_flow_version": "pre_mt_behavior",
            "nonce": str(code),
            "auth_secure_device_id": "",
            "encrypted_msisdn": "",
            "nonce_length": len(str(code)),
            "is_sms_retriever_success": 0,
            "network_bssid": None,
            "lois_settings": {"lois_token": ""},
            "aac": self.aac or ""
        }

        server_params = {
            "event_request_id": str(uuid.uuid4()),
            "code_submit_source": "manual",
            "text_input_id": "6zk43v:26",
            "lara_usage": "true",
            "context_data": context_data,
            "device_id": self.device_id,
            "family_device_id": self.family_device_id,
            "waterfall_id": self.waterfall_id,
            "offline_experiment_group": "caa_iteration_v6_perf_fb_2",
            "layered_homepage_experiment_group": None,
            "machine_id": self.machine_id,
            "si_device_param_network_info": NETWORK_INFO,
            "is_platform_login": 0,
            "is_from_logged_in_switcher": 0,
            "is_from_logged_out": 1,
            "access_flow_version": "pre_mt_behavior",
            "login_surface": "account_recovery",
            "login_entry_point": "account_recovery"
        }

        variables = {
            "params": {
                "params": json.dumps({
                    "params": json.dumps({
                        "client_input_params": client_input,
                        "server_params": server_params
                    })
                }),
                "bloks_versioning_id": "14d1c55d115409a68cfa6b14990df38004d4c8a1dd85e461d8d1db00d239e454",
                "app_id": "com.bloks.www.caa.ar.submit_code.async"
            },
            "scale": "1",
            "nt_context": NT_CONTEXT
        }

        form_data = {
            "generate_session_cookies": "1",
            "method": "post",
            "format": "json",
            "server_timestamps": "true",
            "locale": "en_US",
            "purpose": "fetch",
            "fb_api_req_friendly_name": "FbBloksActionRootQuery-com.bloks.www.caa.ar.submit_code.async",
            "fb_api_caller_class": "graphservice",
            "client_doc_id": DOC_ID_ACTION,
            "fb_api_client_context": '{"is_background":false}',
            "variables": json.dumps(variables),
            "fb_api_analytics_tags": '["GraphServices"]',
            "client_trace_id": str(uuid.uuid4())
        }
        self.session.headers["X-FB-Friendly-Name"] = form_data["fb_api_req_friendly_name"]
        resp = self.session.post(self.GRAPHQL_URL, data=form_data, timeout=30)
        res_text = resp.text

        session = self._extract_session(res_text)
        if session and session.get("access_token"):
            self.log_cb("success", "Xác nhận mã Email thành công!")
            return "SUCCESS", session

        if "Incorrect code" in res_text or "invalid" in res_text.lower():
            self.log_cb("error", "Mã xác nhận Email không đúng hoặc đã hết hạn!")
            return "INVALID_CODE", {"error": "Mã xác nhận Email không đúng"}

        return "ERROR", {"raw": res_text}

    # ================== BƯỚC 4: GET COOKIES & CONVERT TOKENS ==================
    def get_cookies_and_tokens(self, access_token: str, session_data: dict = None):
        self.log_cb("info", "Đang trích xuất Session Cookies...")
        session_data = session_data or {}
        cookies_dict = {}

        # 1. Thu thập các cookie có sẵn từ embedded payload hoặc session hiện tại
        if session_data.get("embedded_cookies"):
            cookies_dict.update(session_data["embedded_cookies"])

        if hasattr(self, "session") and self.session and hasattr(self.session, "cookies"):
            for k, v in self.session.cookies.items():
                if k in ("c_user", "xs", "fr", "datr", "sb", "wd", "dpr", "m_pixel_ratio"):
                    cookies_dict[k] = v

        endpoints = [
            "https://b-api.facebook.com/method/auth.getSessionforApp",
            "https://api.facebook.com/method/auth.getSessionforApp",
            "https://graph.facebook.com/method/auth.getSessionforApp"
        ]
        target_app_ids = [None, "350685531728", "6628568379", "256002347743983", "134856469851704"]

        headers = {
            "User-Agent": BASE_HEADERS.get("User-Agent", "Mozilla/5.0"),
            "Content-Type": "application/x-www-form-urlencoded"
        }

        got_valid_cookies = bool(cookies_dict.get("c_user") and cookies_dict.get("xs"))

        if not got_valid_cookies and access_token:
            proxy_modes = [self.session.proxies if (hasattr(self, "session") and self.session.proxies) else None]
            if proxy_modes[0] is not None:
                proxy_modes.append(None)  # Thử trực tiếp nếu proxy lỗi

            for cur_proxy in proxy_modes:
                if got_valid_cookies:
                    break
                s = requests.Session()
                s.verify = False
                adapter = HTTPAdapter(max_retries=Retry(total=1, connect=1, read=1, backoff_factor=0.3))
                s.mount("https://", adapter)
                s.mount("http://", adapter)
                if cur_proxy:
                    s.proxies = cur_proxy

                for url in endpoints:
                    if got_valid_cookies:
                        break
                    for app_id in target_app_ids:
                        req_data = {
                            "access_token": access_token,
                            "format": "json",
                            "generate_session_cookies": "1"
                        }
                        if app_id:
                            req_data["new_app_id"] = str(app_id)

                        for method in ("GET", "POST"):
                            try:
                                if method == "GET":
                                    r = s.get(url, params=req_data, headers=headers, timeout=8)
                                else:
                                    r = s.post(url, data=req_data, headers=headers, timeout=8)

                                if r.status_code == 200:
                                    res_data = r.json()
                                    if isinstance(res_data, dict) and "session_cookies" in res_data:
                                        for c in res_data["session_cookies"]:
                                            if "name" in c and "value" in c:
                                                cookies_dict[c["name"]] = c["value"]
                                        if cookies_dict.get("c_user") or cookies_dict.get("xs"):
                                            got_valid_cookies = True
                                            break
                            except Exception:
                                pass
                        if got_valid_cookies:
                            break

        # 3. Fallback tái tạo chính xác từ session_key và uid nếu vẫn thiếu c_user hoặc xs
        target_uid = str(session_data.get("uid") or self.username or "").strip()
        if target_uid and ("c_user" not in cookies_dict or not cookies_dict["c_user"]):
            cookies_dict["c_user"] = target_uid

        if ("xs" not in cookies_dict or not cookies_dict["xs"]) and session_data.get("session_key"):
            sk = str(session_data["session_key"]).strip()
            # session_key có định dạng: <prefix>.<token>.<timestamp>.<shard>-<uid>
            m = re.match(r'^\d+\.([^.]+)\.(\d+)\.(\d+)-(\d+)$', sk)
            if m:
                xs_token, timestamp, shard, sk_uid = m.groups()
                cookies_dict["xs"] = f"{shard}:{xs_token}:{timestamp}"
                if "c_user" not in cookies_dict:
                    cookies_dict["c_user"] = sk_uid

        # Thêm các cookie còn lại nếu có trong session cookies
        if hasattr(self, "session") and self.session and hasattr(self.session, "cookies"):
            for k, v in self.session.cookies.items():
                if k not in cookies_dict:
                    cookies_dict[k] = v

        # Sắp xếp theo thứ tự chuẩn c_user, xs, fr, datr, sb,...
        priority = ["c_user", "xs", "fr", "datr", "sb"]
        parts = []
        for k in priority:
            if k in cookies_dict and cookies_dict[k]:
                parts.append(f"{k}={cookies_dict[k]}")
        for k, v in cookies_dict.items():
            if k not in priority and v:
                parts.append(f"{k}={v}")

        cookies_str = "; ".join(parts)
        if cookies_str:
            self.log_cb("success", f"Cookies: {cookies_str[:80]}...")
        else:
            self.log_cb("warning", "Không tìm thấy session cookies.")

        return cookies_str, cookies_dict

    # ================== LOGIN MASTER ==================
    def login(self, captcha_code: str = None, allow_prompt_email: bool = False):
        status, data, _ = self.send_login_request()
        if status == "2FA_REQUIRED":
            status, data = self.handle_2fa(data["context_data"])
        elif status == "EMAIL_CODE_REQUIRED":
            if not allow_prompt_email:
                return {"status": "EMAIL_CODE_REQUIRED", "message": "Yêu cầu mã Email (bỏ qua, không nhập OTP)", "data": data}
            status, data = self.handle_email_code(data["context_data"])
        elif status == "CAPTCHA_REQUIRED":
            status, data = self.handle_captcha(data["context_data"], captcha_code=captcha_code)
            retry_count = 0
            max_retries = 10
            while status == "CAPTCHA_WRONG" and retry_count < max_retries and data.get("context_data"):
                retry_count += 1
                self.log_cb("warning", f"Thử giải lại Captcha lần {retry_count}/{max_retries}...")
                status, data = self.handle_captcha(
                    data["context_data"],
                    captcha_code=None,
                    direct_img_url=data.get("direct_img_url"),
                    direct_persist_data=data.get("direct_persist_data")
                )

            if status == "2FA_REQUIRED":
                status, data = self.handle_2fa(data["context_data"])
            elif status == "EMAIL_CODE_REQUIRED":
                if not allow_prompt_email or not self.allow_prompt_otp:
                    return {"status": "EMAIL_CODE_REQUIRED", "message": "Yêu cầu mã Email (bỏ qua, không nhập OTP)", "data": data}
                status, data = self.handle_email_code(data["context_data"])

        if status != "SUCCESS":
            err_msg = data.get("message") or data.get("error") or "Đăng nhập thất bại"
            return {"status": status, "message": err_msg, "data": data}

        access_token = data.get("access_token")
        uid = data.get("uid") or self.username
        cookies_str, cookies_dict = self.get_cookies_and_tokens(access_token, session_data=data)

        result = {
            "status": "SUCCESS",
            "uid": uid,
            "access_token": access_token,
            "secret": data.get("secret"),
            "session_key": data.get("session_key"),
            "device_id": self.device_id,
            "machine_id": self.machine_id,
            "cookies": cookies_str,
            "cookies_dict": cookies_dict
        }
        self.log_cb("success", f"Đăng nhập thành công cho UID: {uid}")
        return result

    def login_until_success(
        self,
        captcha_code: str = None,
        max_attempts: int = None,
        max_fails: int = 3,
        max_email_retries: int = 3,
        allow_prompt_email: bool = False,
        delay: float = 1.5,
        stop_event=None,
        max_otp_retries: int = None
    ):
        attempt = 0
        failed_count = 0
        otp_retry_count = 0
        effective_otp_retries = max_otp_retries if max_otp_retries is not None else max_email_retries

        if max_attempts is not None:
            effective_max_attempts = max_attempts
            if max_attempts > max_fails:
                max_fails = max_attempts
        else:
            effective_max_attempts = max(max_fails + 1, effective_otp_retries + 1)

        last_res = None
        while attempt < effective_max_attempts:
            if stop_event and stop_event.is_set():
                self.log_cb("warning", "Tiến trình đăng nhập đã được dừng bởi người dùng.")
                return {"status": "STOPPED", "message": "Đã dừng bởi người dùng"}
            attempt += 1
            if attempt > 1:
                self.log_cb("info", f"\n=== THỬ LẠI LẦN {attempt}/{effective_max_attempts} (Số lần thất bại: {failed_count}/{max_fails}) ===")
                if self.random_device:
                    self.device_id = str(uuid.uuid4())
                    self.family_device_id = self.device_id
                    self.secure_family_device_id = str(uuid.uuid4())
                    self.waterfall_id = str(uuid.uuid4())
                    self.headers_infra_flow_id = str(uuid.uuid4())
                    self.machine_id = generate_machine_id()
                self._init_session()

            # Luôn kiểm soát việc nhập OTP (mặc định False: không mở popup hỏi OTP)
            res = self.login(captcha_code=captcha_code if attempt == 1 else None, allow_prompt_email=allow_prompt_email)
            last_res = res
            status = res.get("status")
            if status == "SUCCESS":
                return res
            if status in ("WRONG_PASSWORD", "CHECKPOINT", "EMAIL_CODE_CANCELLED"):
                return res

            is_otp_required = (
                status in (
                    "EMAIL_CODE_REQUIRED",
                    "2FA_CODE_REQUIRED",
                    "SMS_CODE_REQUIRED",
                    "OTP_REQUIRED",
                    "DEVICE_APPROVAL",
                    "INVALID_2FA",
                )
                or (isinstance(status, str) and ("CODE_REQUIRED" in status or ("INVALID_" in status and "_CODE" in status)))
            )

            if is_otp_required:
                if otp_retry_count < effective_otp_retries:
                    otp_retry_count += 1
                    failed_count += 1
                    self.log_cb("warning", f"[!] Tài khoản yêu cầu xác thực OTP ({status}). Tự động login lại ({otp_retry_count}/{effective_otp_retries}) để né OTP...")
                else:
                    self.log_cb("error", f"[-] Đã thử login lại {otp_retry_count}/{effective_otp_retries} lần vẫn yêu cầu OTP ({status}) -> Bỏ qua, tuyệt đối không nhập OTP.")
                    return {"status": status, "message": f"Đòi OTP (bỏ qua, đã thử né {otp_retry_count} lần)", "data": res.get("data")}
            else:
                failed_count += 1
                err_msg = res.get("message") or status
                self.log_cb("warning", f"[!] Đăng nhập không thành công (Lần {failed_count}): {err_msg}")

            if failed_count > max_fails:
                self.log_cb("error", f"[-] Đăng nhập thất bại quá {max_fails} lần ({failed_count} lần thử không thành công) -> Dừng.")
                return res

            if stop_event and stop_event.is_set():
                return {"status": "STOPPED", "message": "Đã dừng bởi người dùng"}
            time.sleep(delay)

        return last_res or {"status": "MAX_ATTEMPTS_EXCEEDED", "message": f"Vượt quá số lần thử tối đa ({effective_max_attempts})"}


# ================== CLI ==================
def parse_data_login(data_str: str):
    parts = [p.strip() for p in data_str.split("|")]
    uid = parts[0] if len(parts) > 0 else ""
    pwd = parts[1] if len(parts) > 1 else ""
    two2fa = parts[2] if len(parts) > 2 else ""
    proxy_val = parts[3] if (len(parts) > 3 and parts[3]) else proxy
    return uid, pwd, two2fa, proxy_val


def gui_login(*args, **kwargs):
    from gui_login import gui_login as _gui_login
    return _gui_login(*args, **kwargs)


def main():
    default_uid, default_pwd, default_2fa, default_proxy = parse_data_login(data_login)

    parser = argparse.ArgumentParser(description="Facebook FB4A Hardcoded v1.har Login")
    parser.add_argument("-u", "--uid", required=False, default=None, help=f"UID/Email Facebook (mặc định từ data_login: {default_uid})")
    parser.add_argument("-p", "--password", required=False, default=None, help="Mật khẩu Facebook")
    parser.add_argument("-2fa", "--two2fa", required=False, default=None, help="Mã 2FA Key hoặc OTP")
    parser.add_argument("-proxy", "--proxy", required=False, default=None, help="Proxy host:port hoặc host:port:user:pass")
    parser.add_argument("-mid", "--machine-id", required=False, default=None, help="Machine ID tùy chỉnh (để trống sẽ tự động random)")
    parser.add_argument("-captcha", "--captcha", required=False, default=None, help="Mã giải Captcha (nếu có)")
    parser.add_argument("--max-fails", type=int, default=3, help="Số lần thất bại tối đa trước khi dừng (mặc định: 3)")
    parser.add_argument("--email-retries", type=int, default=3, help="Số lần tự động login lại khi gặp yêu cầu mã Email trước khi hỏi OTP (mặc định: 3)")
    parser.add_argument("--auto-retry", action="store_true", help="Tự động thử lại không giới hạn (tối đa 50 lần) cho đến khi thành công")
    parser.add_argument("--gui", action="store_true", help="Khởi chạy giao diện đồ họa GUI")

    args = parser.parse_args()
    uid = args.uid or default_uid
    pwd = args.password or default_pwd
    two2fa = args.two2fa if args.two2fa is not None else default_2fa
    proxy_val = args.proxy or default_proxy
    mid_val = args.machine_id or machine_id
    captcha_val = args.captcha

    if args.gui:
        acc_str = f"{uid}|{pwd}" + (f"|{two2fa}" if two2fa else "")
        gui_login(accounts=acc_str, proxy=proxy_val)
        return

    app = FacebookAppLogin(username=uid, password=pwd, two2fa=two2fa, proxy=proxy_val, machine_id=mid_val, random_device=True)
    if args.auto_retry:
        res = app.login_until_success(captcha_code=captcha_val, max_attempts=50, max_fails=50, max_email_retries=args.email_retries)
    else:
        res = app.login_until_success(captcha_code=captcha_val, max_fails=args.max_fails, max_email_retries=args.email_retries)
    print("\n" + "="*50)
    print("KẾT QUẢ ĐĂNG NHẬP:")
    print(json.dumps(res, indent=2, ensure_ascii=False))
    print("="*50)


if __name__ == "__main__":
    main()
