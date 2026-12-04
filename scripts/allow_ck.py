import time,random,sys,httpx,base64,uuid,json

class REQUESTS_FACEBOOK:
    def __init__(self,Cookie):
        self.api = httpx.Client(http2=True,timeout=60,follow_redirects=True)
        self.api.headers.update({
            'accept':'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7',
            'accept-language':'en-GB,en-US;q=0.9,en;q=0.8,vi;q=0.7',
            'dpr':'0.8',
            'priority':'u=0, i',
            'sec-ch-prefers-color-scheme':'light',
            'sec-ch-ua':'"Not(A:Brand";v="8", "Chromium";v="144", "Google Chrome";v="144"',
            'sec-ch-ua-full-version-list':'"Not(A:Brand";v="8.0.0.0", "Chromium";v="144.0.7559.133", "Google Chrome";v="144.0.7559.133"',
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
        url = self.api.get(url = f'https://www.facebook.com/',timeout=30).url
        html = self.api.get(url = url,timeout=30).text

        self.fb_dtsg = html.split(r'''["DTSGInitialData",[],{"token":"''')[1].split(r'''"},''')[0]
        self.jazoest = html.split(r'''&jazoest=''')[1].split(r'''",''')[0]
        self.LSD = html.split(r'''["LSD",[],{"token":"''')[1].split(r'''"},''')[0]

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
            'variables':r'''{"input":{"client_mutation_id":"2","actor_id":"%s","device_id":null,"experience_id":"%s","extra_params_json":"{\"__aectx__\":\"{\\\"id\\\":\\\"%s\\\",\\\"flows\\\":[{\\\"id\\\":\\\"user_cookie_choice_v2\\\",\\\"prompts\\\":[{\\\"id\\\":\\\"user_cookie_choice_granular_control\\\"}]}]}\"}","flow":"USER_COOKIE_CHOICE_V2","inputs_json":"{\"other_company_trackers_on_foa\":\"\",\"advertising\":\"\",\"analytics\":\"\",\"content_and_media\":\"\",\"productivity\":\"\",\"fb_trackers_on_other_companies\":\"\",\"ADOBE_MARKETO\":\"\",\"GOOGLE_ADS\":\"\",\"KOCHAVA\":\"\",\"LINKEDIN_MARKETING\":\"\",\"SALESFORCE_MARKETING\":\"\",\"X_ADS\":\"\",\"GOOGLE_ANALYTICS\":\"\",\"MEDALLIA\":\"\",\"AMAZON_AWS_CONTENT\":\"\",\"BRIGHTEDGE\":\"\",\"CLOUDFRONT\":\"\",\"GIPHY\":\"\",\"GOOGLE_MEDIA\":\"\",\"NEW_YORK_TIMES\":\"\",\"SOUNDCLOUD\":\"\",\"SPOTIFY\":\"\",\"SPREAKER\":\"\",\"TED\":\"\",\"TENOR\":\"\",\"TIKTOK\":\"\",\"VIMEO\":\"\",\"X\":\"\",\"YOUTUBE\":\"\",\"APPLE_PAY\":\"\",\"CHILI_PIPER\":\"\",\"GOOGLE\":\"\",\"JIO\":\"\",\"MAPBOX\":\"\",\"card_index_0_learnt_more\":\"\",\"card_index_1_learnt_more\":\"\",\"card_index_2_learnt_more\":\"\",\"card_index_3_learnt_more\":\"\"}","outcome":"APPROVED","outcome_data_json":"{}","prompt":"USER_COOKIE_CHOICE_GRANULAR_CONTROL","runtime":"SAHARA","source":"pft_user_cookie_choice","surface":"FACEBOOK_COMET"}}''' % (self.uid,UUID,UUID),
            "server_timestamps": "true",
            "doc_id": "9822638027828705"
        }

        a = self.api.post(url = 'https://www.facebook.com/api/graphql/',headers = {
            'content-type':'application/x-www-form-urlencoded',
            "origin":"https://www.facebook.com",
            "referer":"https://www.facebook.com/",
            'accept': '*/*',
        },data = data)

if __name__ == "__main__":
    cookie = ""
    fb = REQUESTS_FACEBOOK(cookie)
    fb.allow()
