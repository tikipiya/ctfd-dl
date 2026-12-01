"""CTFd API クライアント."""
import logging
import re
import requests
from typing import List, Dict, Optional, Any
from urllib.parse import urljoin, urlparse

logger = logging.getLogger(__name__)

# API リクエストのタイムアウト（秒）。タイムアウト無しだとサーバの
# 無応答で処理が無期限に止まるため、全ての API 呼び出しで使う。
DEFAULT_TIMEOUT = 30
# list_challenges のページネーション上限。サーバが異常な meta を
# 返しても無限ループにならないようにする。
MAX_PAGES = 1000


class CTFdClient:
    """CTFd API クライアント."""

    def __init__(
        self,
        base_url: str,
        api_token: Optional[str] = None,
        username: Optional[str] = None,
        password: Optional[str] = None,
    ):
        """
        クライアントを初期化.

        Args:
            base_url: CTFd インスタンスのベースURL
            api_token: API トークン（優先）
            username: ユーザ名（Tokenがない場合）
            password: パスワード（Tokenがない場合）
        """
        url_str = (base_url or "").strip().rstrip("/")
        if url_str and not (url_str.startswith("http://") or url_str.startswith("https://")):
            url_str = f"https://{url_str}"

        self.base_url = url_str
        self.api_token = api_token
        self.username = username
        self.password = password
        self.session = requests.Session()
        self.authenticated = False

        # HTTPS をチェック
        # 方針: HTTP は強制ブロックしない。ローカルで立てる CTFd など
        # http:// でしか動かないインスタンスがあるため。ただし HTTP では
        # API トークンやパスワードが平文で送信されるため、HTTPS の利用を
        # 強く推奨する。トークン送信そのものを避ける選択肢はない（API を
        # 使う以上、認証情報の送信は必須のため）。
        if self.base_url and not self.base_url.startswith("https://"):
            logger.warning(
                f"BASE_URL が HTTPS ではありません: {self.base_url}。"
                "API トークンやパスワードが平文で送信されます。"
                "可能であれば HTTPS の CTFd インスタンスを使ってください。"
            )

    def authenticate(self) -> bool:
        """
        認証を実行.

        Returns:
            認証成功時 True
        """
        if self.api_token:
            return self._authenticate_with_token()
        elif self.username and self.password:
            return self._authenticate_with_credentials()
        else:
            logger.error("認証情報が設定されていません（API_TOKEN または USERNAME/PASSWORD）")
            return False

    def _authenticate_with_token(self) -> bool:
        """Token 認証を実行."""
        try:
            self.session.headers.update({"Authorization": f"Token {self.api_token}"})
            # 認証確認のためユーザ情報を取得
            response = self.session.get(
                f"{self.base_url}/api/v1/users/me", timeout=DEFAULT_TIMEOUT
            )
            if response.status_code == 200:
                self.authenticated = True
                logger.info("Token 認証に成功しました")
                return True
            else:
                logger.error(f"Token 認証に失敗しました: {response.status_code}")
                return False
        except Exception as e:
            logger.error(f"Token 認証中にエラーが発生しました: {e}")
            return False

    def _authenticate_with_credentials(self) -> bool:
        """ユーザ名/パスワード認証を実行."""
        try:
            # CSRF トークンを取得
            login_page = self.session.get(f"{self.base_url}/login", timeout=DEFAULT_TIMEOUT)
            if login_page.status_code != 200:
                logger.error(f"ログインページの取得に失敗しました: {login_page.status_code}")
                return False

            # CSRF トークンを抽出（CTFd の実装に依存）
            # 一般的には hidden input または meta tag から取得
            csrf_token = None
            if "csrfNonce" in login_page.text:
                match = re.search(r'csrfNonce["\']?\s*[:=]\s*["\']([^"\']+)["\']', login_page.text)
                if match:
                    csrf_token = match.group(1)

            # ログインリクエスト
            login_data = {
                "name": self.username,
                "password": self.password,
            }
            if csrf_token:
                login_data["nonce"] = csrf_token

            response = self.session.post(
                f"{self.base_url}/login",
                data=login_data,
                allow_redirects=False,
                timeout=DEFAULT_TIMEOUT,
            )

            if response.status_code not in [200, 302]:
                logger.error(f"ログインに失敗しました: {response.status_code}")
                return False
            if not self.session.cookies:
                logger.error("認証に失敗しました（Cookie が設定されませんでした）")
                return False

            # Cookie が付いただけでは認証成功とは限らない（失敗時にも
            # セッション Cookie が付く場合がある）ため、認証済み API で
            # 実際にユーザ情報を取得して確認する。
            verify = self.session.get(
                f"{self.base_url}/api/v1/users/me", timeout=DEFAULT_TIMEOUT
            )
            if verify.status_code == 200:
                self.authenticated = True
                logger.info("ユーザ名/パスワード認証に成功しました")
                return True
            logger.error(f"認証の確認に失敗しました: {verify.status_code}")
            return False
        except Exception as e:
            logger.error(f"認証中にエラーが発生しました: {e}")
            return False

    def list_challenges(self) -> List[Dict[str, Any]]:
        """
        課題一覧を取得.

        Returns:
            課題のリスト
        """
        if not self.authenticated:
            logger.error("認証されていません")
            return []

        try:
            challenges = []
            page = 1
            while page <= MAX_PAGES:
                response = self.session.get(
                    f"{self.base_url}/api/v1/challenges",
                    params={"page": page},
                    timeout=DEFAULT_TIMEOUT,
                )
                if response.status_code != 200:
                    logger.error(f"課題一覧の取得に失敗しました: {response.status_code}")
                    break

                data = response.json()
                if "data" in data:
                    page_challenges = data["data"]
                    if not page_challenges:
                        break
                    challenges.extend(page_challenges)
                    # ページネーション確認
                    meta = data.get("meta", {})
                    if meta.get("page", page) >= meta.get("pages", 1):
                        break
                    page += 1
                else:
                    break
            else:
                logger.warning(
                    f"課題一覧の取得が {MAX_PAGES} ページの上限に達しました。"
                    "取得しきれていない課題がある可能性があります。"
                )

            logger.info(f"{len(challenges)} 件の課題を取得しました")
            return challenges
        except Exception as e:
            logger.error(f"課題一覧の取得中にエラーが発生しました: {e}")
            return []

    def get_challenge(self, challenge_id: int) -> Optional[Dict[str, Any]]:
        """
        課題詳細を取得.

        Args:
            challenge_id: 課題ID

        Returns:
            課題詳細データ
        """
        if not self.authenticated:
            logger.error("認証されていません")
            return None

        try:
            response = self.session.get(
                f"{self.base_url}/api/v1/challenges/{challenge_id}",
                timeout=DEFAULT_TIMEOUT,
            )
            if response.status_code == 200:
                data = response.json()
                return data.get("data")
            else:
                logger.warning(f"課題 {challenge_id} の取得に失敗しました: {response.status_code}")
                return None
        except Exception as e:
            logger.error(f"課題 {challenge_id} の取得中にエラーが発生しました: {e}")
            return None

    def get_file_url(self, relative_path: str) -> str:
        """
        ファイルの絶対URLを取得.

        サーバから返されたファイルパスは、CTFd インスタンス自身の
        ホストにしかつなげない。絶対URLや `//evil.example/...` の
        ようなネットワークパス参照で外部ホストが指定された場合、
        認証済み Session（Authorization ヘッダ付き）でそのホストに
        リクエストが飛び、API トークンが漏れるため拒否する。

        Args:
            relative_path: 相対パスまたは絶対URL

        Returns:
            絶対URL

        Raises:
            ValueError: 外部ホストのURLが指定された場合、または
                base_url が設定されていない場合
        """
        if not self.base_url:
            raise ValueError("base_url が設定されていません")
        base_host = (urlparse(self.base_url).hostname or "").lower()
        if not base_host:
            raise ValueError(f"base_url のホストを判定できません: {self.base_url}")

        if relative_path.startswith("http://") or relative_path.startswith("https://"):
            candidate = relative_path
        elif relative_path.startswith("//"):
            # ネットワークパス参照（//evil.example/...）は外部ホストに
            # 解決されるため拒否する。
            raise ValueError(f"外部ホストのファイルURLは許可されていません: {relative_path}")
        elif relative_path.startswith("/"):
            candidate = urljoin(self.base_url, relative_path)
        else:
            candidate = urljoin(f"{self.base_url}/", relative_path)

        parsed = urlparse(candidate)
        if parsed.scheme not in ("http", "https"):
            raise ValueError(f"許可されていないスキームのファイルURLです: {relative_path}")
        if (parsed.hostname or "").lower() != base_host:
            raise ValueError(
                f"ファイルURLのホストが base_url と異なります: {relative_path} "
                f"(base_url: {self.base_url})"
            )
        return candidate
