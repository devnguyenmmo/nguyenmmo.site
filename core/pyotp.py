import base64
import hashlib
import hmac
import struct
import time


class TOTP:
    def __init__(self, secret, digits=6, interval=30, digest=hashlib.sha1):
        self.secret = str(secret or '').replace(' ', '').upper()
        self.digits = int(digits)
        self.interval = int(interval)
        self.digest = digest

    def at(self, for_time):
        padding = '=' * ((8 - len(self.secret) % 8) % 8)
        key = base64.b32decode(f"{self.secret}{padding}", casefold=True)
        counter = int(float(for_time) // self.interval)
        message = struct.pack('>Q', counter)
        token = hmac.new(key, message, self.digest).digest()
        offset = token[-1] & 0x0F
        code = struct.unpack('>I', token[offset:offset + 4])[0] & 0x7FFFFFFF
        return str(code % (10 ** self.digits)).zfill(self.digits)

    def now(self):
        return self.at(time.time())
