"""Instagram Graph API: raqobatchilarni ko'rish (Business Discovery) va Reels joylash.

Rasmiy API ishlatiladi. Talablar (README ga qarang):
  * Sizning akkauntingiz Business yoki Creator bo'lishi va Facebook sahifaga ulangan bo'lishi;
  * Meta ilovasida ruxsatlar: instagram_basic, instagram_content_publish,
    pages_show_list, pages_read_engagement, business_management;
  * Raqobatchilar ham Business/Creator akkaunt bo'lishi kerak (Business Discovery sharti).
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import requests

GRAPH = "https://graph.facebook.com"
RUPLOAD = "https://rupload.facebook.com/ig-api-upload"


class InstagramError(RuntimeError):
    pass


class InstagramClient:
    def __init__(self, ig_user_id: str, access_token: str, api_version: str = "v21.0",
                 session: requests.Session | None = None):
        if not ig_user_id or not access_token:
            raise InstagramError("IG_USER_ID va IG_ACCESS_TOKEN o'rnatilmagan")
        self.user_id = ig_user_id
        self.token = access_token
        self.version = api_version
        self.http = session or requests.Session()

    def _url(self, path: str) -> str:
        return f"{GRAPH}/{self.version}/{path.lstrip('/')}"

    def _check(self, resp: requests.Response) -> dict[str, Any]:
        try:
            data = resp.json()
        except ValueError:
            raise InstagramError(f"HTTP {resp.status_code}: {resp.text[:300]}") from None
        if resp.status_code >= 400 or "error" in data:
            err = data.get("error", {})
            raise InstagramError(f"{err.get('type', 'Error')}: {err.get('message', resp.text[:300])}")
        return data

    # --- Business Discovery -------------------------------------------------
    def recent_media(self, username: str, limit: int = 30) -> list[dict[str, Any]]:
        fields = (
            f"business_discovery.username({username})"
            f"{{followers_count,media.limit({limit})"
            "{id,caption,like_count,comments_count,media_type,media_product_type,permalink,timestamp}}"
        )
        resp = self.http.get(self._url(self.user_id), params={"fields": fields, "access_token": self.token},
                             timeout=60)
        data = self._check(resp)
        bd = data.get("business_discovery", {})
        media = bd.get("media", {}).get("data", [])
        for m in media:
            m["author"] = username
            m["followers_count"] = bd.get("followers_count")
        return media

    # --- Reels publishing (resumable upload, video hosting kerak emas) --------
    def publish_reel(self, video: Path, caption: str, share_to_feed: bool = True,
                     poll_seconds: int = 10, timeout_seconds: int = 900) -> str:
        create = self.http.post(
            self._url(f"{self.user_id}/media"),
            data={
                "media_type": "REELS",
                "upload_type": "resumable",
                "caption": caption,
                "share_to_feed": "true" if share_to_feed else "false",
                "access_token": self.token,
            },
            timeout=60,
        )
        container_id = self._check(create)["id"]

        size = video.stat().st_size
        with video.open("rb") as fh:
            up = self.http.post(
                f"{RUPLOAD}/{self.version}/{container_id}",
                headers={"Authorization": f"OAuth {self.token}", "offset": "0", "file_size": str(size)},
                data=fh,
                timeout=600,
            )
        self._check(up)

        deadline = time.monotonic() + timeout_seconds
        while True:
            st = self._check(self.http.get(
                self._url(container_id),
                params={"fields": "status_code,status", "access_token": self.token},
                timeout=60,
            ))
            code = st.get("status_code")
            if code == "FINISHED":
                break
            if code in {"ERROR", "EXPIRED"}:
                raise InstagramError(f"Video qayta ishlanmadi: {st.get('status')}")
            if time.monotonic() > deadline:
                raise InstagramError("Instagram videoni qayta ishlashi juda uzoq cho'zildi")
            time.sleep(poll_seconds)

        pub = self.http.post(
            self._url(f"{self.user_id}/media_publish"),
            data={"creation_id": container_id, "access_token": self.token},
            timeout=60,
        )
        return self._check(pub)["id"]
