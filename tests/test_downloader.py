"""ダウンローダーのテスト."""
import pytest
import tempfile
import os
from unittest.mock import Mock, patch, MagicMock
from ctfd_downloader.downloader import Downloader
import requests


class TestDownloader:
    """Downloader のテスト."""

    def setup_method(self):
        """テスト前のセットアップ."""
        self.temp_dir = tempfile.mkdtemp()
        self.session = Mock()
        self.downloader = Downloader(
            session=self.session,
            max_workers=2,
            max_attempts=3,
            backoff_base=2.0,
        )

    def teardown_method(self):
        """テスト後のクリーンアップ."""
        import shutil
        shutil.rmtree(self.temp_dir)

    def test_download_file_success(self):
        """ダウンロード成功テスト."""
        dest_path = os.path.join(self.temp_dir, "test_file.txt")
        os.makedirs(os.path.dirname(dest_path), exist_ok=True)

        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.headers = {"Content-Length": "9"}
        mock_response.iter_content = lambda chunk_size: [b"test data"]

        self.session.get.return_value = mock_response

        result = self.downloader.download_file(
            "https://example.com/file.txt",
            dest_path,
            overwrite=False,
        )

        assert result is True
        assert os.path.exists(dest_path)
        # テンポラリファイルが残っていないこと
        leftovers = [n for n in os.listdir(self.temp_dir) if n.endswith(".tmp")]
        assert leftovers == []

    def test_download_file_skip_existing(self):
        """既存ファイルのスキップテスト."""
        dest_path = os.path.join(self.temp_dir, "existing_file.txt")
        os.makedirs(os.path.dirname(dest_path), exist_ok=True)
        with open(dest_path, "w") as f:
            f.write("existing")

        result = self.downloader.download_file(
            "https://example.com/file.txt",
            dest_path,
            overwrite=False,
        )

        assert result is True
        # セッションのgetが呼ばれていないことを確認
        self.session.get.assert_not_called()

    def test_download_file_404_error(self):
        """404エラーのテスト."""
        mock_response = Mock()
        mock_response.status_code = 404
        self.session.get.return_value = mock_response

        dest_path = os.path.join(self.temp_dir, "not_found.txt")
        os.makedirs(os.path.dirname(dest_path), exist_ok=True)

        result = self.downloader.download_file(
            "https://example.com/notfound.txt",
            dest_path,
            overwrite=False,
        )

        assert result is False

    def test_download_file_rate_limit(self):
        """レート制限のテスト."""
        mock_response_429 = Mock()
        mock_response_429.status_code = 429
        mock_response_429.headers = {"Retry-After": "1"}

        mock_response_200 = Mock()
        mock_response_200.status_code = 200
        mock_response_200.headers = {"Content-Length": "9"}
        mock_response_200.iter_content = lambda chunk_size: [b"test data"]

        self.session.get.side_effect = [mock_response_429, mock_response_200]

        dest_path = os.path.join(self.temp_dir, "rate_limited.txt")
        os.makedirs(os.path.dirname(dest_path), exist_ok=True)

        with patch("time.sleep"):  # スリープをモック
            result = self.downloader.download_file(
                "https://example.com/file.txt",
                dest_path,
                overwrite=False,
            )

        assert result is True

    def test_download_file_invalid_retry_after(self):
        """Retry-After が不正な値でも失敗せずリトライするテスト."""
        mock_response_429 = Mock()
        mock_response_429.status_code = 429
        mock_response_429.headers = {"Retry-After": "not-a-number"}

        mock_response_200 = Mock()
        mock_response_200.status_code = 200
        mock_response_200.headers = {"Content-Length": "9"}
        mock_response_200.iter_content = lambda chunk_size: [b"test data"]

        self.session.get.side_effect = [mock_response_429, mock_response_200]

        dest_path = os.path.join(self.temp_dir, "bad_retry_after.txt")
        with patch("time.sleep"):
            result = self.downloader.download_file(
                "https://example.com/file.txt",
                dest_path,
                overwrite=False,
            )

        assert result is True
        assert os.path.exists(dest_path)

    def test_download_file_invalid_content_length(self):
        """Content-Length が不正な値でもダウンロードできるテスト."""
        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.headers = {"Content-Length": "not-a-number"}
        mock_response.iter_content = lambda chunk_size: [b"test data"]
        self.session.get.return_value = mock_response

        dest_path = os.path.join(self.temp_dir, "bad_length.txt")
        result = self.downloader.download_file(
            "https://example.com/file.txt",
            dest_path,
            overwrite=False,
        )

        assert result is True

    def test_download_file_incomplete_content_length(self):
        """Content-Length と実サイズが違う場合は不完全として残さないテスト."""
        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.headers = {"Content-Length": "100"}
        mock_response.iter_content = lambda chunk_size: [b"test data"]
        self.session.get.return_value = mock_response

        dest_path = os.path.join(self.temp_dir, "incomplete.txt")
        result = self.downloader.download_file(
            "https://example.com/file.txt",
            dest_path,
            overwrite=False,
        )

        assert result is False
        assert not os.path.exists(dest_path)
        assert [n for n in os.listdir(self.temp_dir) if n.endswith(".tmp")] == []

    def test_download_file_too_large(self):
        """サイズ上限を超えるファイルはダウンロードしないテスト."""
        small_downloader = Downloader(
            session=self.session,
            max_workers=2,
            max_attempts=1,
            backoff_base=2.0,
            max_file_size=10,
        )
        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.headers = {"Content-Length": "100"}
        self.session.get.return_value = mock_response

        dest_path = os.path.join(self.temp_dir, "too_large.txt")
        result = small_downloader.download_file(
            "https://example.com/file.txt",
            dest_path,
            overwrite=False,
        )

        assert result is False
        assert not os.path.exists(dest_path)

    def test_download_file_symlink_dest_rejected(self):
        """保存先がシンボリックリンクの場合は書き込まないテスト."""
        target_path = os.path.join(self.temp_dir, "target.txt")
        with open(target_path, "w") as f:
            f.write("original")
        dest_path = os.path.join(self.temp_dir, "link.txt")
        os.symlink(target_path, dest_path)

        result = self.downloader.download_file(
            "https://example.com/file.txt",
            dest_path,
            overwrite=True,
        )

        assert result is False
        self.session.get.assert_not_called()
        with open(target_path) as f:
            assert f.read() == "original"

    def test_download_files_parallel_duplicate_dest(self):
        """並列ダウンロードで保存先が重複した場合は1回だけ取得するテスト."""
        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.headers = {"Content-Length": "9"}
        mock_response.iter_content = lambda chunk_size: [b"test data"]
        self.session.get.return_value = mock_response

        dest_path = os.path.join(self.temp_dir, "dup.txt")
        results = self.downloader.download_files_parallel(
            [
                ("https://example.com/a.txt", dest_path),
                ("https://example.com/b.txt", dest_path),
            ],
            overwrite=False,
        )

        assert self.session.get.call_count == 1
        assert results[dest_path] is True  # 1回目だけダウンロードされる

