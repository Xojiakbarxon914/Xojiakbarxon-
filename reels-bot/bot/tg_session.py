"""HTTPS_PROXY / SSL_CERT_FILE muhit o'zgaruvchilarini hisobga oladigan aiogram sessiyasi.

aiogram'ning standart sessiyasi proxy'ni muhitdan o'qimaydi va faqat certifi sertifikatlariga ishonadi.
Korporativ yoki bulut proxy ortidagi serverlarda shu sessiya ishlatiladi.
"""

from __future__ import annotations

import os
import ssl

from aiogram.__meta__ import __version__
from aiogram.client.session.aiohttp import AiohttpSession
from aiohttp import ClientSession
from aiohttp.hdrs import USER_AGENT
from aiohttp.http import SERVER_SOFTWARE


class EnvProxySession(AiohttpSession):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        cafile = os.environ.get("SSL_CERT_FILE")
        if cafile and os.path.exists(cafile):
            self._connector_init["ssl"] = ssl.create_default_context(cafile=cafile)

    async def create_session(self) -> ClientSession:
        if self._should_reset_connector:
            await self.close()
        if self._session is None or self._session.closed:
            self._session = ClientSession(
                connector=self._connector_type(**self._connector_init),
                headers={USER_AGENT: f"{SERVER_SOFTWARE} aiogram/{__version__}"},
                trust_env=True,  # HTTPS_PROXY va NO_PROXY
            )
            self._should_reset_connector = False
        return self._session


def env_has_proxy() -> bool:
    return any(os.environ.get(k) for k in ("HTTPS_PROXY", "https_proxy"))
