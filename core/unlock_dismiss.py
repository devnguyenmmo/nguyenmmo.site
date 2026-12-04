import requests,time,random
import re
import uuid
try:
    from core import pyotp
except ImportError:
    import pyotp
import string
import json
#cookie = input('cookie : ')
vang = "\033[1;33m"
red = "\033[1;31m"
luc = "\033[1;32m"


def dismiss_checkpoint_601(cookie, proxies=None, timeout=30):
  """Dismiss checkpoint 601051028565049 and verify the same cookie afterwards."""
  cookie = str(cookie or '').strip()
  if 'c_user=' not in cookie:
    return {'success': False, 'status': 'invalid_cookie', 'cookie_dead': True}

  checkpoint_url = 'https://m.facebook.com/checkpoint/601051028565049/'
  headers = {
    'User-Agent': 'Mozilla/5.0 (Linux; Android 15; RMX5020 Build/AP3A.240617.008) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/139.0.7258.143 Mobile Safari/537.36',
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8',
    'Content-Type': 'application/x-www-form-urlencoded',
    'Origin': 'https://m.facebook.com',
    'Referer': checkpoint_url,
    'Accept-Language': 'vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7',
    'Cookie': cookie,
  }

  session = requests.Session()
  session.trust_env = False
  if proxies:
    session.proxies.update(proxies)
  session.headers.update(headers)

  try:
    response = session.get(
      checkpoint_url,
      timeout=timeout,
      allow_redirects=True,
    )
    html = response.text or ''
    final_url = str(getattr(response, 'url', '') or '')

    if 'id="login_form"' in html or '/login/' in final_url.lower() or 'login.php' in final_url.lower():
      return {'success': False, 'status': 'login_required', 'cookie_dead': True}
    if 'checkpoint/1501092823525282' in html:
      return {'success': False, 'status': 'other_checkpoint', 'cookie_dead': False}

    checkpoint_form_match = re.search(
      r'<form\b[^>]*action=["\'][^"\']*(?:checkpoint/601051028565049|/submit/?)[^"\']*["\'][^>]*>.*?</form>',
      html,
      re.IGNORECASE | re.DOTALL,
    )
    checkpoint_form = checkpoint_form_match.group(0) if checkpoint_form_match else ''

    def form_input_value(name):
      for input_tag in re.findall(r'<input\b[^>]*>', checkpoint_form, re.IGNORECASE):
        name_match = re.search(r'\bname\s*=\s*(["\'])(.*?)\1', input_tag, re.IGNORECASE)
        if not name_match or name_match.group(2).lower() != name.lower():
          continue
        value_match = re.search(r'\bvalue\s*=\s*(["\'])(.*?)\1', input_tag, re.IGNORECASE)
        if value_match:
          return value_match.group(2)
      return ''

    fb_dtsg = form_input_value('fb_dtsg')
    jazoest = form_input_value('jazoest')
    if not fb_dtsg or not jazoest:
      # The requested URL always contains the checkpoint ID, even when Facebook
      # serves a normal authenticated page. Verify the account state instead of
      # treating a missing form as a failed unlock.
      verify_response = session.get(
        'https://www.facebook.com/me',
        timeout=timeout,
        allow_redirects=False,
      )
      verify_location = str(verify_response.headers.get('Location', '') or '').lower()
      verify_html = verify_response.text or ''

      if '/login/' in verify_location or 'login.php' in verify_location or 'id="login_form"' in verify_html:
        return {'success': False, 'status': 'login_required', 'cookie_dead': True}

      checkpoint_match = re.search(
        r'checkpoint(?:/|%2F)(\d{3,})',
        verify_location + '\n' + verify_html,
        re.IGNORECASE,
      )
      if checkpoint_match:
        status = 'checkpoint_form_missing' if checkpoint_match.group(1) == '601051028565049' else 'other_checkpoint'
        return {'success': False, 'status': status, 'cookie_dead': False}

      return {
        'success': True,
        'status': 'not_required',
        'cookie_dead': False,
        'cookie': cookie,
      }

    post_response = session.post(
      checkpoint_url + 'submit/',
      data={
        'jazoest': jazoest,
        'fb_dtsg': fb_dtsg,
      },
      timeout=timeout,
      allow_redirects=True,
    )

    cookie_values = {}
    for part in cookie.split(';'):
      part = part.strip()
      if '=' in part:
        key, value = part.split('=', 1)
        cookie_values[key.strip()] = value.strip()
    cookie_values.update(session.cookies.get_dict())
    unlocked_cookie = '; '.join(
      f'{key}={value}' for key, value in cookie_values.items()
    )
    session.headers['Cookie'] = unlocked_cookie

    verify_response = session.get(
      'https://www.facebook.com/me',
      timeout=timeout,
      allow_redirects=False,
    )
    verify_location = str(verify_response.headers.get('Location', '') or '').lower()
    verify_html = verify_response.text or ''

    if '/login/' in verify_location or 'login.php' in verify_location or 'id="login_form"' in verify_html:
      return {'success': False, 'status': 'login_required', 'cookie_dead': True}
    if '601051028565049' in verify_location or '601051028565049' in verify_html:
      return {'success': False, 'status': 'checkpoint_remains', 'cookie_dead': False}

    return {
      'success': True,
      'status': 'dismissed',
      'cookie_dead': False,
      'cookie': unlocked_cookie,
      'http_status': post_response.status_code,
    }
  except requests.exceptions.RequestException as error:
    return {
      'success': False,
      'status': 'request_error',
      'cookie_dead': False,
      'error': type(error).__name__,
    }
  finally:
    session.close()
def unlockforaccout(i, proxies=None):
  session = requests.Session()
  session.trust_env = False
  if proxies:
    session.proxies.update(proxies)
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
          cookie = cookie.replace(ttdatr,'')
          cookie = ttdatr + cookie
        elif int(checker) == 0:
          ttdatr = 'datr' + ttdatr
          cookie = cookie.replace(ttdatr,'')
          cookie = ttdatr + '; ' + cookie
        else:
          ttdatr = ttdatr.split(';')[0]
          ttdatr = 'datr' + ttdatr + ';'
          cookie = cookie.replace(ttdatr,'')
          cookie = ttdatr + cookie
      except:
        luuloick(i)
  except:
    luuloick(i);
  headers = {
    'User-Agent': 'Mozilla/5.0 (Linux; Android 15; RMX5020 Build/AP3A.240617.008) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/139.0.7258.143 Mobile Safari/537.36',
    #'User-Agent': 'Dalvik/2.1.0 (Linux; U; Android 9; 23113RKC6C Build/PQ3A.190705.08211809) [FBAN/FB4A;FBAV/417.0.0.33.65;FBPN/com.facebook.katana;FBLC/vi_VN;FBBV/480086274;FBCR/MobiFone;FBMF/Redmi;FBBD/Redmi;FBDV/23113RKC6C;FBSV/9;FBCA/x86:armeabi-v7a;FBDM/{density=1.5,width=1280,height=720};FB_FW/1;FBRV/0;]',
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
  try:
    dt = session.get('https://www.facebook.com/',headers=headers,cookies={'cookie':cookie}).text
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
    response = session.post(f'https://m.facebook.com/checkpoint/601051028565049/submit/', cookies={'cookie':cookie}, headers=headers, data=data).text
  finally:
    session.close()




class FacebookLogin:
    def __init__(self, uid_phone_mail="", password="", twwwoo2fa="", proxies=None):
        self.uid_phone_mail = uid_phone_mail
        self.password = password
        self.twwwoo2fa = twwwoo2fa
        self.proxies = dict(proxies) if proxies else None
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
            "account_switcher_uids": '["'+self.uid_phone_mail+'"]',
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
        self.session.trust_env = False
        if self.proxies:
            self.session.proxies.update(self.proxies)

    def login(self):

        response = self.session.post(self.url, headers=self.headers, data=self.data)
       # print(response.text)
        response_json = response.json()

        try:
            twofactor_code = pyotp.TOTP(self.twwwoo2fa).now()
            response_2 = self.session.post('https://b-graph.facebook.com/auth/login', data={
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
        #    print(response_2.text)
            
            # Parse và in token + cookies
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
                return [response_2_json['access_token'],cookies_string.rstrip('; ')]
                    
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

  






def unlock(cookie, i, proxies=None):
  session = requests.Session()
  session.trust_env = False
  if proxies:
    session.proxies.update(proxies)
  headers = {
    'User-Agent': 'Mozilla/5.0 (Linux; Android 15; RMX5020 Build/AP3A.240617.008) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/139.0.7258.143 Mobile Safari/537.36',
   # 'User-Agent': 'Dalvik/2.1.0 (Linux; U; Android 9; 23113RKC6C Build/PQ3A.190705.08211809) [FBAN/FB4A;FBAV/417.0.0.33.65;FBPN/com.facebook.katana;FBLC/vi_VN;FBBV/480086274;FBCR/MobiFone;FBMF/Redmi;FBBD/Redmi;FBDV/23113RKC6C;FBSV/9;FBCA/x86:armeabi-v7a;FBDM/{density=1.5,width=1280,height=720};FB_FW/1;FBRV/0;]',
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
  dt = session.get('https://www.facebook.com/',headers=headers,cookies={'cookie':cookie}).text
  #open('data.txt','w').write(dt)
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
      fb_login = FacebookLogin(uid_phone_mail, password, twwwoo2fa, proxies=proxies)
      status1 = fb_login.login()
      if status1:
        cuoicung = f"{uid_phone_mail}|{password}|{twwwoo2fa}|{status1[0]}|{status1[1]}"
        unlockforaccout(cuoicung, proxies=proxies)
        accout(cuoicung)
        return 0
      else:
        return 5
    except:
      return 3
   # return 0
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
  response = session.post(f'https://m.facebook.com/checkpoint/601051028565049/submit/', cookies={'cookie':cookie}, headers=headers, data=data).text
  return 1
  #open('data.txt','w',encoding='utf8').write(response)

def luu(dulieu):
  open('loc.txt',"a",encoding='utf-8').write(dulieu + '\n')


def accout(dulieu):
  open('accout.txt',"a",encoding='utf-8').write(dulieu + '\n')

def luuloick(dulieu):
  open('loikhongcocookie.txt',"a",encoding='utf-8').write(dulieu + '\n')

def checkpoint(dulieu):
  open('checkpoint.txt',"a",encoding='utf-8').write(dulieu + '\n')

def saipass(dulieu):
  open('saipass.txt',"a",encoding='utf-8').write(dulieu + '\n')

def no2fa(dulieu):
  open('no2fa.txt',"a",encoding='utf-8').write(dulieu + '\n')
# acc = open('acclive.txt','r', encoding='utf-8').read().split('\n')

cookie_str = ""
acc = [cookie_str] if __name__ == "__main__" else []

for i in acc:
  if i.strip() == '':
    continue
  try:
    tam = i.split('|')
    cookie = ''
    for j in tam:
      if 'datr' in j and 'c_user' in j:
        cookie = j.strip()
        break
    if cookie == '':
      luuloick(i)
      continue
    vitridatr = cookie.find('datr')
    if vitridatr <= 5:
      pass
    else:
      try:
        ttdatr = cookie.split('datr')[1].strip()
        checker = ttdatr.count(';')
        if int(checker) == 1:
          ttdatr = 'datr' + ttdatr
          cookie = cookie.replace(ttdatr,'')
          cookie = ttdatr + cookie
        elif int(checker) == 0:
          ttdatr = 'datr' + ttdatr
          cookie = cookie.replace(ttdatr,'')
          cookie = ttdatr + '; ' + cookie
        else:
          ttdatr = ttdatr.split(';')[0]
          ttdatr = 'datr' + ttdatr + ';'
          cookie = cookie.replace(ttdatr,'')
          cookie = ttdatr + cookie
      except:
        luuloick(i)
        continue
  except:
    luuloick(i);continue
  
  
  try:
    kiemtra = unlock(cookie,i)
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
  time.sleep(random.randint(1,10))
'''
info = infofb(cookie)
unlock(cookie)
'''
