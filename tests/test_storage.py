"""ストレージのテスト."""
import pytest
import tempfile
import shutil
from pathlib import Path
from ctfd_downloader.storage import Storage


class TestStorage:
    """Storage のテスト."""

    def setup_method(self):
        """テスト前のセットアップ."""
        self.temp_dir = tempfile.mkdtemp()
        self.storage = Storage(root_dir=self.temp_dir, sanitize_names=True)

    def teardown_method(self):
        """テスト後のクリーンアップ."""
        shutil.rmtree(self.temp_dir)

    def test_sanitize_filename_basic(self):
        """基本的なファイル名正規化テスト."""
        assert self.storage.sanitize_filename("test.txt") == "test.txt"
        assert self.storage.sanitize_filename("test file.zip") == "test file.zip"

    def test_sanitize_filename_forbidden_chars(self):
        """禁止文字の除去テスト."""
        assert self.storage.sanitize_filename("test<>file.zip") == "test_file.zip"
        assert self.storage.sanitize_filename("test:file.zip") == "test_file.zip"
        assert self.storage.sanitize_filename("test/file.zip") == "test_file.zip"

    def test_sanitize_filename_multiple_underscores(self):
        """連続アンダースコアの正規化テスト."""
        assert self.storage.sanitize_filename("test___file.zip") == "test_file.zip"

    def test_sanitize_filename_long_name(self):
        """長いファイル名の切り詰めテスト."""
        long_name = "a" * 300
        result = self.storage.sanitize_filename(long_name)
        assert len(result) == 255

    def test_sanitize_filename_empty(self):
        """空文字列の処理テスト."""
        assert self.storage.sanitize_filename("") == "unnamed"
        assert self.storage.sanitize_filename("   ") == "unnamed"

    def test_sanitize_filename_dotdot(self):
        """「..」はデフォルト名に置き換えられるテスト."""
        assert self.storage.sanitize_filename("..") == "unnamed"
        assert self.storage.sanitize_filename(".") == "unnamed"

    def test_get_challenge_dir_dotdot_stays_within_root(self):
        """カテゴリ/課題名が「..」でも root 配下に収まるテスト."""
        path = self.storage.get_challenge_dir("..", "..")
        assert str(path.resolve()).startswith(str(Path(self.temp_dir).resolve()))

    def test_get_challenge_dir_sanitize_off_still_validated(self):
        """sanitize_names=False でも「..」は root 外に出ないテスト."""
        storage = Storage(root_dir=self.temp_dir, sanitize_names=False)
        path = storage.get_challenge_dir("..", "..")
        assert str(path.resolve()).startswith(str(Path(self.temp_dir).resolve()))

    def test_save_metadata_outside_root_rejected(self):
        """root_dir 配下でない場所への保存は拒否されるテスト."""
        outside = Path(self.temp_dir).parent / "outside_challenge"
        with pytest.raises(ValueError):
            self.storage.save_metadata(outside, {"id": 1, "name": "x"})

    def test_save_metadata_filters_sensitive_keys(self):
        """フラグや秘密情報を含むキーが保存されないテスト."""
        challenge_dir = Path(self.temp_dir) / "test_challenge"
        challenge_dir.mkdir(parents=True)

        metadata = {
            "id": 1,
            "name": "Test Challenge",
            "category": "Web",
            "flags": [{"content": "flag{secret}"}],
            "solution": "do this",
            "api_token": "should-not-save",
            "description": "normal description",
        }
        self.storage.save_metadata(challenge_dir, metadata)

        import json
        with open(challenge_dir / "metadata.json", "r", encoding="utf-8") as f:
            saved_data = json.load(f)
        assert saved_data["id"] == 1
        assert saved_data["name"] == "Test Challenge"
        assert "flags" not in saved_data
        assert "solution" not in saved_data
        assert "api_token" not in saved_data
        assert "flag{secret}" not in json.dumps(saved_data)
        assert saved_data["description"] == "normal description"

    def test_get_challenge_dir(self):
        """課題ディレクトリパスの取得テスト."""
        path = self.storage.get_challenge_dir("Web", "SQLi 101")
        assert isinstance(path, Path)
        assert "Web" in str(path)
        assert "SQLi" in str(path)

    def test_get_challenge_dir_uncategorized(self):
        """カテゴリなしの場合のテスト."""
        path = self.storage.get_challenge_dir("", "Test Challenge")
        assert "Uncategorized" in str(path)

    def test_save_metadata(self):
        """メタデータ保存テスト."""
        challenge_dir = Path(self.temp_dir) / "test_challenge"
        challenge_dir.mkdir(parents=True)

        metadata = {
            "id": 1,
            "name": "Test Challenge",
            "category": "Web",
            "value": 100,
        }
        self.storage.save_metadata(challenge_dir, metadata)

        metadata_path = challenge_dir / "metadata.json"
        assert metadata_path.exists()

        import json
        with open(metadata_path, "r", encoding="utf-8") as f:
            saved_data = json.load(f)
        assert saved_data["id"] == 1
        assert "fetched_at" in saved_data

    def test_save_readme(self):
        """README保存テスト."""
        challenge_dir = Path(self.temp_dir) / "test_challenge"
        challenge_dir.mkdir(parents=True)

        metadata = {
            "name": "Test Challenge",
            "category": "Web",
            "value": 100,
            "description": "<p>Test description</p>",
            "files": ["/files/test.zip"],
        }
        self.storage.save_readme(challenge_dir, metadata)

        readme_path = challenge_dir / "README.md"
        assert readme_path.exists()

        content = readme_path.read_text(encoding="utf-8")
        assert "Test Challenge" in content
        assert "Web" in content
        assert "100" in content

