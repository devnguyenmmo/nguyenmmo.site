import random
import string
import requests
import time
import sys
import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext

# ============= CẤU HÌNH =============
LOGIN_PASSWORD = ""
PROXY_KEY = ""
PROXY_REGION = "random"

# ============= HÀM TẠO RANDOM =============
def random_string(length=10):
    return ''.join(random.choices(string.ascii_lowercase + string.digits, k=length))

def random_email():
    username = random_string(12)
    domains = ["gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "mail.com"]
    return f"{username}@{random.choice(domains)}"

def random_fp():
    return random_string(18)

def random_fullname():
    prefixes = ["Nguyen", "Tran", "Le", "Pham", "Hoang", "Vu", "Dao", "Dang", "Bui", "Do"]
    suffixes = ["A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K", "L", "M", "N", "O", "P", "Q", "R", "S", "T"]
    return f"{random.choice(prefixes)}{random.choice(suffixes)}{random.randint(1, 999)}"

# ============= HÀM LẤY PROXY =============
def get_proxy(max_retries=5):
    new_url = f"https://api.kiotproxy.com/api/v1/proxies/new?key={PROXY_KEY}&region={PROXY_REGION}"
    current_url = f"https://api.kiotproxy.com/api/v1/proxies/current?key={PROXY_KEY}"
    
    for attempt in range(max_retries):
        try:
            response = requests.get(new_url, timeout=10)
            result = response.json()
            if result.get("success"):
                return result["data"]
        except:
            pass
        
        try:
            response = requests.get(current_url, timeout=10)
            result = response.json()
            if result.get("success"):
                return result["data"]
        except:
            pass
        
        if attempt < max_retries - 1:
            time.sleep(3)
    
    return None

def create_proxy_dict(proxy_info):
    if not proxy_info:
        return None
    http_proxy = proxy_info.get("http", "")
    if http_proxy:
        return {
            "http": f"http://{http_proxy}",
            "https": f"http://{http_proxy}"
        }
    return None

# ============= HÀM ĐĂNG KÝ =============
def register(proxies=None):
    register_url = "https://api-qq88.traffic90.com/api/v1/auth/register"
    
    email = random_email()
    fp = random_fp()
    fullname = random_fullname()
    
    register_headers = {
        "Accept": "application/json, text/plain, */*",
        "Content-Type": "application/json",
        "Origin": "https://qq88.traffic90.com",
        "Referer": "https://qq88.traffic90.com/",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36",
        "gac": fp
    }
    
    register_data = {
        "fullName": fullname,
        "email": email,
        "password": LOGIN_PASSWORD,
        "fp": fp
    }
    
    try:
        register_response = requests.post(register_url, headers=register_headers, json=register_data, proxies=proxies, timeout=30)
        
        if register_response.status_code != 200:
            return None, None, "", "", False
        
        register_result = register_response.json()
        
        if register_result.get("status") != 1:
            return None, None, "", "", False
        
        user_id = register_result.get("data", {}).get("user", {}).get("_id", "")
        return email, fp, fullname, user_id, True
        
    except Exception as e:
        return None, None, "", "", False

# ============= HÀM ĐĂNG NHẬP =============
def login(email, fp, proxies=None):
    login_url = "https://api-qq88.traffic90.com/api/v1/auth/login"
    
    login_headers = {
        "Accept": "application/json, text/plain, */*",
        "Content-Type": "application/json",
        "Origin": "https://qq88.traffic90.com",
        "Referer": "https://qq88.traffic90.com/",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36"
    }
    
    login_data = {
        "email": email,
        "password": LOGIN_PASSWORD,
        "fp": fp
    }
    
    try:
        login_response = requests.post(login_url, headers=login_headers, json=login_data, proxies=proxies, timeout=30)
        
        if login_response.status_code != 200:
            return None
        
        login_result = login_response.json()
        
        if login_result.get("status") != 1:
            return None
        
        token = login_result["data"]["tokens"]
        return token
        
    except Exception as e:
        return None

# ============= HÀM UPDATE USER =============
def update_user(user_id, email, fullname, new_fp, token, proxies=None):
    update_url = f"https://api-qq88.traffic90.com/api/v1/user/{user_id}"
    
    update_headers = {
        "Accept": "application/json, text/plain, */*",
        "Content-Type": "application/json",
        "Api_key": "",
        "Authorization": f"Bearer {token}",
        "Origin": "https://qq88.traffic90.com",
        "Referer": "https://qq88.traffic90.com/",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36"
    }
    
    update_data = {
        "email": email,
        "fullName": fullname,
        "fp": new_fp
    }
    
    try:
        update_response = requests.put(update_url, headers=update_headers, json=update_data, proxies=proxies, timeout=30)
        
        if update_response.status_code != 200:
            return False, update_response.text
        
        update_result = update_response.json()
        
        if update_result.get("status") != 1:
            return False, update_result.get("message", "Unknown error")
        
        return True, "Update thanh cong!"
        
    except Exception as e:
        return False, str(e)

# ============= CLI MODE =============
def main_cli():
    print("QQ88 AUTO REGISTER LOGIN")
    
    proxy_info = get_proxy()
    
    if not proxy_info:
        print("KHONG CO PROXY")
        return
    
    proxies = create_proxy_dict(proxy_info)
    
    email, fp, fullname, user_id, register_success = register(proxies)
    
    if not register_success:
        print("REGISTER FAIL")
        return
    
    token = login(email, fp, proxies)
    
    if not token:
        print("LOGIN FAIL")
        return
    
    print(f"Token: {token}")
    print(f"ID: {user_id}")
    
    new_fp = input("Nhap FP moi: ").strip()
    if not new_fp:
        print("Khong nhap FP")
        return
    
    print("Dang update user...")
    success, message = update_user(user_id, email, fullname, new_fp, token, proxies)
    if success:
        print("Update OK!")
    else:
        print(f"Update FAIL: {message}")

# ============= GUI MODE =============
class QQ88App:
    def __init__(self, root):
        self.root = root
        self.root.title("QQ88 Auto Register Login")
        self.root.geometry("500x650")
        self.root.resizable(False, False)
        
        self.email = ""
        self.fp = ""
        self.fullname = ""
        self.user_id = ""
        self.token = ""
        self.proxy_info = None
        self.proxies = None
        
        style = ttk.Style()
        style.theme_use('clam')
        
        main_frame = ttk.Frame(root, padding="20")
        main_frame.pack(fill=tk.BOTH, expand=True)
        
        title_label = ttk.Label(main_frame, text="QQ88 AUTO REGISTER LOGIN", font=("Arial", 14, "bold"))
        title_label.pack(pady=10)
        
        proxy_frame = ttk.LabelFrame(main_frame, text="Proxy", padding="10")
        proxy_frame.pack(fill=tk.X, pady=5)
        
        self.lbl_proxy = ttk.Label(proxy_frame, text="Chua co proxy")
        self.lbl_proxy.pack(pady=5)
        
        info_frame = ttk.LabelFrame(main_frame, text="Thong tin tai khoan", padding="10")
        info_frame.pack(fill=tk.X, pady=5)
        
        ttk.Label(info_frame, text="Email:").grid(row=0, column=0, sticky=tk.W)
        self.lbl_email = ttk.Label(info_frame, text="-")
        self.lbl_email.grid(row=0, column=1, sticky=tk.W, padx=10)
        
        ttk.Label(info_frame, text="FullName:").grid(row=1, column=0, sticky=tk.W)
        self.lbl_fullname = ttk.Label(info_frame, text="-")
        self.lbl_fullname.grid(row=1, column=1, sticky=tk.W, padx=10)
        
        ttk.Label(info_frame, text="FP:").grid(row=2, column=0, sticky=tk.W)
        self.lbl_fp = ttk.Label(info_frame, text="-")
        self.lbl_fp.grid(row=2, column=1, sticky=tk.W, padx=10)
        
        ttk.Label(info_frame, text="ID:").grid(row=3, column=0, sticky=tk.W)
        self.lbl_id = ttk.Label(info_frame, text="-")
        self.lbl_id.grid(row=3, column=1, sticky=tk.W, padx=10)
        
        ttk.Label(info_frame, text="Token:").grid(row=4, column=0, sticky=tk.W)
        self.lbl_token = ttk.Label(info_frame, text="-")
        self.lbl_token.grid(row=4, column=1, sticky=tk.W, padx=10)
        
        btn_frame = ttk.Frame(main_frame)
        btn_frame.pack(fill=tk.X, pady=10)
        
        self.btn_register = ttk.Button(btn_frame, text="Start", command=self.start_process)
        self.btn_register.pack(fill=tk.X, pady=5)
        
        update_frame = ttk.LabelFrame(main_frame, text="Update FP", padding="10")
        update_frame.pack(fill=tk.X, pady=5)
        
        ttk.Label(update_frame, text="Nhap FP moi:").pack(anchor=tk.W)
        self.entry_fp = ttk.Entry(update_frame)
        self.entry_fp.pack(fill=tk.X, pady=5)
        
        self.btn_update = ttk.Button(update_frame, text="Update User", command=self.update_user)
        self.btn_update.pack(fill=tk.X)
        
        log_frame = ttk.LabelFrame(main_frame, text="Log", padding="10")
        log_frame.pack(fill=tk.BOTH, expand=True, pady=5)
        
        self.txt_log = scrolledtext.ScrolledText(log_frame, height=10, font=("Consolas", 9))
        self.txt_log.pack(fill=tk.BOTH, expand=True)
        
        self.log("San sang!")
    
    def log(self, message):
        self.txt_log.insert(tk.END, f"{message}\n")
        self.txt_log.see(tk.END)
        self.root.update()
    
    def start_process(self):
        # Auto get proxy if not available
        if not self.proxies:
            self.log("Dang lay proxy...")
            self.proxy_info = get_proxy()
            
            if self.proxy_info:
                self.proxies = create_proxy_dict(self.proxy_info)
                proxy_str = self.proxy_info.get("http", "N/A")
                self.lbl_proxy.config(text=proxy_str)
                self.log(f"Proxy OK: {proxy_str}")
            else:
                self.lbl_proxy.config(text="Khong lay duoc proxy")
                self.log("Khong lay duoc proxy!")
                return
        else:
            self.log("Da co proxy, bo qua lay proxy...")
        
        self.btn_register.config(state=tk.DISABLED)
        self.log("Dang dang ky...")
        
        email, fp, fullname, user_id, success = register(self.proxies)
        
        if not success:
            self.log("Dang ky that bai!")
            self.btn_register.config(state=tk.NORMAL)
            return
        
        self.email = email
        self.fp = fp
        self.fullname = fullname
        self.user_id = user_id
        
        self.lbl_email.config(text=email)
        self.lbl_fullname.config(text=fullname)
        self.lbl_fp.config(text=fp)
        self.lbl_id.config(text=user_id)
        
        self.log("Dang ky OK! Dang login...")
        
        token = login(email, fp, self.proxies)
        
        if token:
            self.token = token
            self.lbl_token.config(text=token[:30] + "...")
            self.log("Login OK!")
            self.log(f"Token: {token}")
            self.log(f"ID: {user_id}")
        else:
            self.log("Login that bai!")
        
        self.btn_register.config(state=tk.NORMAL)
    
    def update_user(self):
        if not self.token:
            messagebox.showwarning("Chua login", "Vui long dang ky va login truoc!")
            return
        
        new_fp = self.entry_fp.get().strip()
        if not new_fp:
            messagebox.showwarning("Chua nhap FP", "Vui long nhap FP moi!")
            return
        
        self.btn_update.config(state=tk.DISABLED)
        self.log("Dang update user...")
        
        success, message = update_user(self.user_id, self.email, self.fullname, new_fp, self.token, self.proxies)
        
        if success:
            self.fp = new_fp
            self.lbl_fp.config(text=new_fp)
            self.log(f"Update OK! FP moi: {new_fp}")
        else:
            self.log(f"Update that bai: {message}")
        
        self.btn_update.config(state=tk.NORMAL)

# ============= MAIN =============
if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--cli":
        main_cli()
    else:
        root = tk.Tk()
        app = QQ88App(root)
        root.mainloop()
