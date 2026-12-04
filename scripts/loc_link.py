# -*- coding: utf-8 -*-
import os

INPUT_FILE = "linkfull.txt"
OUTPUT_FILE = "linkfullok.txt"

def normalize_line(line: str) -> str:
    # bỏ khoảng trắng đầu/cuối + bỏ xuống dòng
    return line.strip()

def is_posts_url(url: str) -> bool:
    # chỉ giữ dòng có "/posts/"
    return "/posts/" in url

def main():
    if not os.path.exists(INPUT_FILE):
        print(f"❌ Không tìm thấy file: {INPUT_FILE}")
        return

    with open(INPUT_FILE, "r", encoding="utf-8", errors="ignore") as f:
        raw_lines = f.readlines()

    kept = []
    seen = set()

    removed_not_match = 0
    removed_duplicate = 0

    for line in raw_lines:
        s = normalize_line(line)
        if not s:
            continue

        if not is_posts_url(s):
            removed_not_match += 1
            continue

        # xóa trùng
        if s in seen:
            removed_duplicate += 1
            continue

        seen.add(s)
        kept.append(s)

    with open(OUTPUT_FILE, "w", encoding="utf-8", newline="\n") as f:
        for s in kept:
            f.write(s + "\n")

    print("✅ Đã lọc xong")
    print(f"   - Input : {INPUT_FILE}")
    print(f"   - Output: {OUTPUT_FILE}")
    print(f"   - Giữ lại: {len(kept)} dòng hợp lệ (/posts/)")
    print(f"   - Loại bỏ (không match): {removed_not_match}")
    print(f"   - Loại bỏ (trùng dòng): {removed_duplicate}")

if __name__ == "__main__":
    main()
