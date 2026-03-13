from __future__ import annotations

import base64
import json
import logging
import time

import httpx

from config import settings

logger = logging.getLogger(__name__)


class CathoAuth:
    def __init__(self) -> None:
        self._token: str | None = None
        self._user_id: str | None = None
        self._exp: float = 0

        # Try to load token from .env
        if settings.CATHO_TOKEN:
            self._token = settings.CATHO_TOKEN
            try:
                self._decode_token(self._token)
                if self.is_token_expired():
                    logger.warning("CATHO_TOKEN do .env está expirado")
                    self._token = None
                else:
                    logger.info("Token carregado do .env. userId=%s", self._user_id)
            except Exception:
                logger.warning("CATHO_TOKEN do .env é inválido", exc_info=True)
                self._token = None

        # Override userId if set manually
        if settings.CATHO_USER_ID:
            self._user_id = settings.CATHO_USER_ID

    @property
    def token(self) -> str:
        if self._token is None or self.is_token_expired():
            self._try_login()
        if self._token is None:
            raise RuntimeError(
                "Sem token válido. O login automático requer reCAPTCHA.\n"
                "Copie o cookie 'cactk' do seu browser e cole em CATHO_TOKEN no .env.\n"
                "Copie também o cookie 'ckid' para CATHO_USER_ID.\n"
                "O token dura ~120 dias."
            )
        return self._token

    @property
    def user_id(self) -> str:
        if self._user_id is None:
            _ = self.token  # triggers token load
        if self._user_id is None:
            raise RuntimeError("userId não disponível. Defina CATHO_USER_ID no .env")
        return self._user_id

    def is_token_expired(self) -> bool:
        if self._exp == 0:
            return False  # can't verify, assume valid
        return time.time() >= self._exp - 60

    def _try_login(self) -> None:
        """Attempt login. Will fail if reCAPTCHA is required."""
        if not settings.CATHO_EMAIL or not settings.CATHO_PASSWORD:
            logger.warning("CATHO_EMAIL/PASSWORD não configurados, login automático indisponível")
            return

        logger.info("Tentando login automático no Catho...")
        try:
            response = httpx.post(
                settings.CATHO_LOGIN_URL,
                json={
                    "login": settings.CATHO_EMAIL,
                    "password": settings.CATHO_PASSWORD,
                },
                headers={
                    "Content-Type": "application/json",
                    "User-Agent": settings.USER_AGENT,
                    "x-bypass-token": settings.CATHO_BYPASS_TOKEN,
                    "x-recaptcha-token": "",
                    "x-security-token": settings.CATHO_SECURITY_TOKEN,
                    "Origin": "https://seguro.catho.com.br",
                    "Referer": "https://seguro.catho.com.br/signin/entrar",
                },
                timeout=30,
            )

            if response.status_code != 200:
                logger.warning(
                    "Login automático falhou (status=%d): %s",
                    response.status_code,
                    response.text[:200],
                )
                return

            # Extract JWT from cactk cookie
            token = response.cookies.get("cactk")
            if not token:
                for header_value in response.headers.get_list("set-cookie"):
                    if "cactk=" in header_value:
                        token = header_value.split("cactk=")[1].split(";")[0]
                        break

            if token:
                self._token = token
                self._decode_token(token)
                logger.info("Login automático OK. userId=%s", self._user_id)
            else:
                logger.warning("Login retornou 200 mas sem cookie cactk")

        except Exception:
            logger.warning("Login automático falhou", exc_info=True)

    def _decode_token(self, token: str) -> None:
        """Decode JWT payload to extract userId and expiration."""
        parts = token.split(".")
        if len(parts) < 2:
            raise ValueError("Token JWT inválido")

        payload_b64 = parts[1]
        padding = 4 - len(payload_b64) % 4
        if padding != 4:
            payload_b64 += "=" * padding

        payload = json.loads(base64.urlsafe_b64decode(payload_b64))
        self._user_id = str(payload.get("sub", ""))
        self._exp = float(payload.get("exp", 0))

    def get_auth_headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.token}",
            "User-Agent": settings.USER_AGENT,
        }

    def get_auth_cookies(self) -> dict[str, str]:
        return {
            "cactk": self.token,
            "ckid": self.user_id,
        }
