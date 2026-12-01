"""CTFd クライアントのテスト."""
import pytest
from unittest.mock import Mock, patch, MagicMock
from ctfd_downloader.client import CTFdClient


class TestCTFdClient:
    """CTFdClient のテスト."""

    def test_base_url_trailing_slash_stripped(self):
        """末尾スラッシュ付き base_url の正規化テスト."""
        client = CTFdClient(base_url="https://ctf.example.com/")
        assert client.base_url == "https://ctf.example.com"
        challenge_id = 1
        source_url = f"{client.base_url}/challenges/{challenge_id}"
        assert source_url == "https://ctf.example.com/challenges/1"

    def test_get_file_url_absolute_external_rejected(self):
        """外部ホストの絶対URLは拒否されるテスト."""
        client = CTFdClient(base_url="https://ctf.example.com")
        with pytest.raises(ValueError):
            client.get_file_url("https://example.com/file.zip")

    def test_get_file_url_absolute_same_host(self):
        """同一ホストの絶対URLは許可されるテスト."""
        client = CTFdClient(base_url="https://ctf.example.com")
        url = client.get_file_url("https://ctf.example.com/files/abc123/file.zip")
        assert url == "https://ctf.example.com/files/abc123/file.zip"

    def test_get_file_url_protocol_relative_rejected(self):
        """//evil.example/... のネットワークパス参照は拒否されるテスト."""
        client = CTFdClient(base_url="https://ctf.example.com")
        with pytest.raises(ValueError):
            client.get_file_url("//evil.example.com/file.zip")

    def test_get_file_url_relative_root(self):
        """ルート相対パスの処理テスト."""
        client = CTFdClient(base_url="https://ctf.example.com")
        url = client.get_file_url("/files/abc123/file.zip")
        assert url == "https://ctf.example.com/files/abc123/file.zip"

    def test_get_file_url_relative(self):
        """相対パスの処理テスト."""
        client = CTFdClient(base_url="https://ctf.example.com")
        url = client.get_file_url("files/abc123/file.zip")
        assert url == "https://ctf.example.com/files/abc123/file.zip"

    @patch("ctfd_downloader.client.requests.Session")
    def test_authenticate_with_token_success(self, mock_session_class):
        """Token認証の成功テスト."""
        mock_session = Mock()
        mock_session_class.return_value = mock_session
        mock_response = Mock()
        mock_response.status_code = 200
        mock_session.get.return_value = mock_response

        client = CTFdClient(
            base_url="https://ctf.example.com",
            api_token="test_token",
        )
        result = client.authenticate()

        assert result is True
        assert client.authenticated is True
        mock_session.headers.update.assert_called_once()
        mock_session.get.assert_called_once_with(
            "https://ctf.example.com/api/v1/users/me", timeout=30
        )

    @patch("ctfd_downloader.client.requests.Session")
    def test_authenticate_with_token_failure(self, mock_session_class):
        """Token認証の失敗テスト."""
        mock_session = Mock()
        mock_session_class.return_value = mock_session
        mock_response = Mock()
        mock_response.status_code = 401
        mock_session.get.return_value = mock_response

        client = CTFdClient(
            base_url="https://ctf.example.com",
            api_token="invalid_token",
        )
        result = client.authenticate()

        assert result is False
        assert client.authenticated is False

    @patch("ctfd_downloader.client.requests.Session")
    def test_authenticate_with_credentials_verifies_user(self, mock_session_class):
        """パスワード認証後に /api/v1/users/me で確認するテスト."""
        mock_session = Mock()
        mock_session_class.return_value = mock_session
        mock_session.cookies = {"session": "abc"}

        login_page = Mock()
        login_page.status_code = 200
        login_page.text = "login page"
        login_ok = Mock()
        login_ok.status_code = 302
        me_ok = Mock()
        me_ok.status_code = 200
        mock_session.get.side_effect = [login_page, me_ok]
        mock_session.post.return_value = login_ok

        client = CTFdClient(
            base_url="https://ctf.example.com",
            username="user",
            password="pass",
        )
        assert client.authenticate() is True
        assert client.authenticated is True

    @patch("ctfd_downloader.client.requests.Session")
    def test_authenticate_with_credentials_verification_fails(self, mock_session_class):
        """Cookie が付いても users/me が失敗すれば認証失敗になるテスト."""
        mock_session = Mock()
        mock_session_class.return_value = mock_session
        mock_session.cookies = {"session": "abc"}

        login_page = Mock()
        login_page.status_code = 200
        login_page.text = "login page"
        login_ok = Mock()
        login_ok.status_code = 302
        me_fail = Mock()
        me_fail.status_code = 401
        mock_session.get.side_effect = [login_page, me_fail]
        mock_session.post.return_value = login_ok

        client = CTFdClient(
            base_url="https://ctf.example.com",
            username="user",
            password="pass",
        )
        assert client.authenticate() is False
        assert client.authenticated is False

    def test_list_challenges_pagination_cap(self):
        """ページネーションに上限があるテスト（1000ページで止まる）."""
        client = CTFdClient(base_url="https://ctf.example.com")
        client.authenticated = True

        def fake_get(url, params=None, timeout=None):
            page = params["page"]
            response = Mock()
            response.status_code = 200
            response.json.return_value = {
                "data": [{"id": page}],
                "meta": {"page": page, "pages": 10000},
            }
            return response

        client.session.get = fake_get
        challenges = client.list_challenges()
        assert len(challenges) == 1000

