"""ストレージ管理モジュール."""
import os
import json
import re
import logging
from datetime import datetime
from pathlib import Path
from typing import Dict, Any, Optional

logger = logging.getLogger(__name__)

# メタデータから除外する、秘密情報を含む可能性のあるキー。
# キー名にこれらの文字列を含む場合（大文字小文字を区別しない）、
# そのキーと値を保存しない。フラグや解答、秘密情報が metadata.json
# 経由で漏れるのを防ぐ。
SENSITIVE_KEY_SUBSTRINGS = (
    "flag",
    "solution",
    "secret",
    "password",
    "token",
    "nonce",
    "private",
)


def _filter_sensitive(value: Any) -> Any:
    """秘密情報を含む可能性のあるキーを再帰的に除外する."""
    if isinstance(value, dict):
        filtered: Dict[str, Any] = {}
        for key, item in value.items():
            lowered = str(key).lower()
            if any(word in lowered for word in SENSITIVE_KEY_SUBSTRINGS):
                logger.debug(f"メタデータから秘密情報を含むキーを除外しました: {key}")
                continue
            filtered[key] = _filter_sensitive(item)
        return filtered
    if isinstance(value, list):
        return [_filter_sensitive(item) for item in value]
    return value


class Storage:
    """ストレージ管理クラス."""

    # OS で禁止されている文字
    FORBIDDEN_CHARS = r'[<>:"/\\|?*\x00-\x1f]'
    MAX_FILENAME_LENGTH = 255

    def __init__(self, root_dir: str = "./challenges", sanitize_names: bool = True):
        """
        ストレージを初期化.

        Args:
            root_dir: ルートディレクトリ
            sanitize_names: ファイル名を正規化するか
        """
        self.root_dir = Path(root_dir).resolve()
        self.sanitize_names = sanitize_names
        if not sanitize_names:
            logger.warning(
                "sanitize_names=False です。カテゴリ名や課題名に含まれる "
                "特殊文字がそのままパスに使われます。最終パスが root_dir "
                "配下であることの検証は行いますが、意図しない場所への "
                "書き込みを防ぐため、通常は sanitize_names=True を使ってください。"
            )
        self.root_dir.mkdir(parents=True, exist_ok=True)

    def _ensure_within_root(self, path: Path) -> Path:
        """パスが root_dir 配下であることを検証する.

        Args:
            path: 検証するパス

        Returns:
            resolve() 済みのパス

        Raises:
            ValueError: root_dir 配下でない場合
        """
        resolved = Path(path).resolve()
        if not resolved.is_relative_to(self.root_dir):
            raise ValueError(
                f"保存先パスが root_dir の配下ではありません: {path} "
                f"(root_dir: {self.root_dir})"
            )
        return resolved

    def sanitize_filename(self, name: str) -> str:
        """
        ファイル名を正規化（OS 安全化）.

        Args:
            name: 元のファイル名

        Returns:
            正規化されたファイル名
        """
        if not self.sanitize_names:
            # サニタイズ無効時も "." / ".." / 空文字だけは拒否する。
            # これらはパスそのものを操作するため、設定にかかわらず
            # 危険である。呼び出し側の _ensure_within_root でも
            # 最終チェックを行う。
            if name.strip() in (".", "..", ""):
                return "unnamed"
            return name

        # 禁止文字を除去
        sanitized = re.sub(self.FORBIDDEN_CHARS, "_", name)
        # 連続するアンダースコアを1つに
        sanitized = re.sub(r"_+", "_", sanitized)
        # 先頭・末尾のアンダースコアと空白を除去
        sanitized = sanitized.strip("_ ")
        # 長さ制限
        if len(sanitized) > self.MAX_FILENAME_LENGTH:
            sanitized = sanitized[:self.MAX_FILENAME_LENGTH]
        # "." / ".." / 空文字列はディレクトリトラバーサルに使えるため
        # デフォルト名に置き換える（"." や ".." は禁止文字に含まれない
        # ため、ここで明示的に拒否する必要がある）。
        if sanitized in (".", "..", ""):
            sanitized = "unnamed"

        return sanitized

    def get_challenge_dir(self, category: str, challenge_name: str) -> Path:
        """
        課題ディレクトリのパスを取得.

        Args:
            category: カテゴリ名
            challenge_name: 課題名

        Returns:
            ディレクトリパス

        Raises:
            ValueError: 解決後のパスが root_dir 配下でない場合
        """
        safe_category = self.sanitize_filename(category or "Uncategorized")
        safe_name = self.sanitize_filename(challenge_name)
        challenge_dir = self.root_dir / safe_category / safe_name
        return self._ensure_within_root(challenge_dir)

    def ensure_dir(self, path: Path):
        """
        ディレクトリを作成.

        Args:
            path: ディレクトリパス

        Raises:
            ValueError: root_dir 配下でない場合
        """
        resolved = self._ensure_within_root(path)
        resolved.mkdir(parents=True, exist_ok=True)
        # パーミッション設定（700）
        os.chmod(resolved, 0o700)

    def save_metadata(self, challenge_dir: Path, metadata: Dict[str, Any]):
        """
        メタデータを保存.

        サーバ応答を丸ごと保存しない。フラグや解答、秘密情報を含む
        可能性のあるキーは除外してから保存する。

        Args:
            challenge_dir: 課題ディレクトリ
            metadata: メタデータ辞書
        """
        resolved_dir = self._ensure_within_root(challenge_dir)
        metadata_path = resolved_dir / "metadata.json"
        # fetched_at を追加（元の metadata は変更しない）
        filtered = _filter_sensitive(metadata)
        metadata_with_timestamp = {
            **filtered,
            "fetched_at": datetime.now().isoformat(),
            "source_url": filtered.get("source_url", ""),
        }
        with open(metadata_path, "w", encoding="utf-8") as f:
            json.dump(metadata_with_timestamp, f, indent=2, ensure_ascii=False)
        logger.debug(f"メタデータを保存しました: {metadata_path}")

    def save_readme(self, challenge_dir: Path, metadata: Dict[str, Any]):
        """
        README.md を生成・保存.

        Args:
            challenge_dir: 課題ディレクトリ
            metadata: メタデータ辞書
        """
        resolved_dir = self._ensure_within_root(challenge_dir)
        readme_path = resolved_dir / "README.md"

        # 説明文からHTMLタグを除去（簡易版）
        description = metadata.get("description", "")
        if description:
            import re
            description = re.sub(r"<[^>]+>", "", description)
            description = description.strip()

        # ファイル一覧
        files = metadata.get("files", [])
        file_list = "\n".join([f"- {os.path.basename(f)}" for f in files]) if files else "- （なし）"

        readme_content = f"""# {metadata.get('name', 'Unknown Challenge')}

**カテゴリ:** {metadata.get('category', 'Uncategorized')}
**ポイント:** {metadata.get('value', 0)}
**取得日時:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
**ソースURL:** {metadata.get('source_url', 'N/A')}

## 説明

{description or '（説明なし）'}

## ファイル

{file_list}

## 注意

このファイルは CTFd から自動取得されたものです。
ダウンロードした実行ファイルは直接実行せず、適切な環境で解析してください。
"""

        with open(readme_path, "w", encoding="utf-8") as f:
            f.write(readme_content)
        logger.debug(f"README.md を保存しました: {readme_path}")

    def get_file_path(self, challenge_dir: Path, file_url: str) -> Path:
        """
        ファイルの保存パスを取得.

        Args:
            challenge_dir: 課題ディレクトリ
            file_url: ファイルURL

        Returns:
            ファイルパス

        Raises:
            ValueError: 解決後のパスが root_dir 配下でない場合
        """
        resolved_dir = self._ensure_within_root(challenge_dir)
        files_dir = resolved_dir / "files"
        files_dir.mkdir(exist_ok=True)
        filename = os.path.basename(file_url.split("?")[0])  # クエリパラメータを除去
        safe_filename = self.sanitize_filename(filename)
        dest_path = files_dir / safe_filename
        return self._ensure_within_root(dest_path)
