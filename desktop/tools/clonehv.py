import requests
import threading
import tkinter as tk
from tkinter import ttk

# ================== API CONFIG ==================
URL = "https://clonehv.com/api/BResource.php"
PARAMS = {
    "username": "",
    "password": "",
    "id": "1",
    "amount": "1"
}

TARGET_SUCCESS = 10   # mua đủ 10 sản phẩm
DELAY = 0             # delay = 0s

# ================== GUI ==================
root = tk.Tk()
root.title("Auto Buy CloneHV")
root.geometry("900x400")

accounts = []  # lưu account thành công

frame = ttk.Frame(root)
frame.pack(fill="both", expand=True, padx=10, pady=10)

text = tk.Text(frame, wrap="none")
text.pack(fill="both", expand=True)

btn_frame = ttk.Frame(root)
btn_frame.pack(fill="x", pady=5)

status_label = ttk.Label(btn_frame, text="Status: READY")
status_label.pack(side="left", padx=10)

def copy_all():
    all_text = "\n".join(accounts)
    root.clipboard_clear()
    root.clipboard_append(all_text)

btn_copy = ttk.Button(btn_frame, text="Copy ALL", command=copy_all)
btn_copy.pack(side="right", padx=10)

# ================== CORE LOGIC ==================
def auto_buy():
    success = 0
    count = 0

    while success < TARGET_SUCCESS:
        count += 1
        try:
            r = requests.get(URL, params=PARAMS, timeout=10)
            code = r.status_code

            root.after(0, lambda c=count, s=code:
                       status_label.config(text=f"[{c}] Status: {s}"))

            if code == 200:
                data = r.json()
                for item in data.get("data", {}).get("lists", []):
                    acc = item.get("account")
                    if acc:
                        success += 1
                        accounts.append(acc)

                        root.after(0, lambda a=acc, n=success:
                                   text.insert("end", f"[{n}] {a}\n"))
                        root.after(0, text.see, "end")

                        if success >= TARGET_SUCCESS:
                            break

        except Exception as e:
            root.after(0, lambda err=str(e):
                       status_label.config(text=f"Error: {err}"))

    root.after(0, lambda:
               status_label.config(text=f"✅ HOÀN THÀNH: {TARGET_SUCCESS}/{TARGET_SUCCESS}"))

# ================== START THREAD ==================
threading.Thread(target=auto_buy, daemon=True).start()

root.mainloop()
