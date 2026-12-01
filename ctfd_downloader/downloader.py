"""ファイルダウンローダー."""
import os
import tempfile
import time
import logging
from concurrent.futures import ThreadPoolExecutor, Future, as_completed
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Optional, Callable
import requests
from tqdm import tqdm

logger = logging.getLogger(__name__)

# 1ファイルあたりのサイズ上限（デフォルト 500MB）。これを超える
# ファイルはダウンロードせず、ディスクを埋め尽くすのを防ぐ。
DEFAULT_MAX_FILE_SIZE = 500 * 1024 * 1024
# Retry-After による待機の上限（秒）。サーバが異常な値を返しても
# 長時間止まらないようにする。
MAX_RETRY_AFTER_SECONDS = 3600


def _parse_retry_after(value: object, default: int = 60) -> int:
    """Retry-After ヘッダを秒数に変換する.

    秒数の整数のほか、HTTP-date 形式にも対応する。不正な値は
    デフォルト値に落とす（int() の ValueError で処理を止めない）。
    """
    if value is None:
        return default
    try:
        seconds = int(str(value).strip())
        return max(0, min(seconds, MAX_RETRY_AFTER_SECONDS))
    except (ValueError, TypeError):
        pass
    try:
        retry_at = parsedate_to_datetime(str(value).strip())
        if retry_at is None:
            return default
        if retry_at.tzinfo is None:
            retry_at = retry_at.replace(tzinfo=timezone.utc)
        delta = int((retry_at - datetime.now(timezone.utc)).total_seconds())
        return max(0, min(delta, MAX_RETRY_AFTER_SECONDS))
    except (ValueError, TypeError, OverflowError):
        logger.warning(f"Retry-After ヘッダを解釈できませんでした: {value!r}。{default}秒として扱います")
        return default


def _parse_content_length(value: object) -> int:
    """Content-Length ヘッダをバイト数に変換する.

    不正な値や負の値は 0（不明）として扱う。
    """
    try:
        size = int(str(value).strip())
        return size if size > 0 else 0
    except (ValueError, TypeError, AttributeError):
        logger.warning(f"Content-Length ヘッダを解釈できませんでした: {value!r}")
        return 0


class Downloader:
    """ファイルダウンローダー."""

    def __init__(
        self,
        session: requests.Session,
        max_workers: int = 4,
        max_attempts: int = 3,
        backoff_base: float = 2.0,
        max_file_size: int = DEFAULT_MAX_FILE_SIZE,
    ):
        """
        ダウンローダーを初期化.

        Args:
            session: requests.Session オブジェクト
            max_workers: 並列ダウンロード数
            max_attempts: 最大リトライ回数
            backoff_base: 指数バックオフのベース値
            max_file_size: 1ファイルあたりのサイズ上限（バイト）
        """
        self.session = session
        self.max_workers = max_workers
        self.max_attempts = max_attempts
        self.backoff_base = backoff_base
        self.max_file_size = max_file_size
        self.executor: Optional[ThreadPoolExecutor] = None

    def download_file(
        self,
        url: str,
        dest_path: str,
        overwrite: bool = False,
        progress_callback: Optional[Callable[[int, int], None]] = None,
    ) -> bool:
        """
        ファイルをダウンロード.

        テンポラリファイルに書き込み、完了後にリネームするため、
        途中で失敗した不完全なファイルが完成品として残らない。
        既存の保存先がシンボリックリンクの場合は書き込まない。

        Args:
            url: ダウンロードURL
            dest_path: 保存先パス
            overwrite: 既存ファイルを上書きするか
            progress_callback: 進捗コールバック (downloaded, total)

        Returns:
            成功時 True
        """
        # 既存の保存先がシンボリックリンクの場合、そのリンク先への
        # 書き込みになるため拒否する。
        if os.path.islink(dest_path):
            logger.error(f"保存先がシンボリックリンクです（書き込みを拒否）: {dest_path}")
            return False
        if os.path.exists(dest_path) and not overwrite:
            logger.debug(f"ファイルが既に存在します（スキップ）: {dest_path}")
            return True
        if os.path.exists(dest_path) and not os.path.isfile(dest_path):
            logger.error(f"保存先が通常ファイルではありません: {dest_path}")
            return False

        # ディレクトリを作成
        parent_dir = os.path.dirname(dest_path) or "."
        os.makedirs(parent_dir, exist_ok=True)

        for attempt in range(self.max_attempts):
            temp_path = None
            try:
                response = self.session.get(url, stream=True, timeout=30)
                if response.status_code == 429:
                    # レート制限
                    retry_after = _parse_retry_after(
                        response.headers.get("Retry-After", 60)
                    )
                    logger.warning(f"レート制限に達しました。{retry_after}秒待機します")
                    time.sleep(retry_after)
                    continue

                if response.status_code != 200:
                    logger.error(f"ダウンロードに失敗しました: {url} (ステータス: {response.status_code})")
                    if attempt < self.max_attempts - 1:
                        wait_time = self.backoff_base ** attempt
                        logger.info(f"{wait_time}秒後にリトライします...")
                        time.sleep(wait_time)
                        continue
                    return False

                # Content-Length を取得
                total_size = _parse_content_length(response.headers.get("Content-Length", 0))
                if total_size > self.max_file_size:
                    logger.error(
                        f"ファイルサイズが上限を超えています: {url} "
                        f"({total_size} バイト > 上限 {self.max_file_size} バイト)"
                    )
                    return False
                chunk_size = 8192

                # テンポラリファイルに書き込み、完了後にリネームする。
                # 途中で失敗した場合はテンポラリファイルを削除する。
                fd, temp_path = tempfile.mkstemp(
                    dir=parent_dir, prefix=".ctfd-dl-", suffix=".tmp"
                )
                try:
                    with os.fdopen(fd, "wb") as f:
                        downloaded = 0
                        for chunk in response.iter_content(chunk_size=chunk_size):
                            if chunk:
                                downloaded += len(chunk)
                                if downloaded > self.max_file_size:
                                    raise ValueError(
                                        f"ファイルサイズが上限を超えました: {url} "
                                        f"(上限 {self.max_file_size} バイト)"
                                    )
                                f.write(chunk)
                                if progress_callback:
                                    progress_callback(downloaded, total_size)
                except Exception:
                    if temp_path and os.path.exists(temp_path):
                        os.remove(temp_path)
                    raise

                # Content-Length と実際のサイズが一致しない場合は不完全な
                # ダウンロードとして扱い、完成品として残さない。
                if total_size and downloaded != total_size:
                    logger.error(
                        f"ダウンロードが不完全です: {url} "
                        f"({downloaded} / {total_size} バイト)"
                    )
                    if temp_path and os.path.exists(temp_path):
                        os.remove(temp_path)
                    return False

                os.replace(temp_path, dest_path)
                temp_path = None
                logger.info(f"ダウンロード完了: {dest_path}")
                return True

            except requests.exceptions.RequestException as e:
                logger.warning(f"ダウンロード中にエラーが発生しました（試行 {attempt + 1}/{self.max_attempts}）: {e}")
                if temp_path and os.path.exists(temp_path):
                    os.remove(temp_path)
                if attempt < self.max_attempts - 1:
                    wait_time = self.backoff_base ** attempt
                    time.sleep(wait_time)
                else:
                    logger.error(f"ダウンロードに失敗しました: {url}")
                    return False
            except Exception as e:
                logger.error(f"予期しないエラーが発生しました: {e}")
                if temp_path and os.path.exists(temp_path):
                    os.remove(temp_path)
                return False

        return False

    def download_files_parallel(
        self,
        file_list: list[tuple[str, str]],
        overwrite: bool = False,
    ) -> dict[str, bool]:
        """
        複数ファイルを並列ダウンロード.

        Args:
            file_list: (url, dest_path) のタプルのリスト
            overwrite: 既存ファイルを上書きするか

        Returns:
            {dest_path: success} の辞書
        """
        results: dict[str, bool] = {}
        # 重複する保存先を検出する。同じ場所に並列で書き込むと
        # ファイルが壊れるため、2回目以降はダウンロードしない。
        seen: set[str] = set()
        unique_list: list[tuple[str, str]] = []
        for url, dest_path in file_list:
            if dest_path in seen:
                logger.error(f"保存先が重複しています（スキップ）: {dest_path} ({url})")
                results[dest_path] = False
                continue
            seen.add(dest_path)
            unique_list.append((url, dest_path))

        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            futures: dict[Future, tuple[str, str]] = {}
            for url, dest_path in unique_list:
                future = executor.submit(self.download_file, url, dest_path, overwrite)
                futures[future] = (url, dest_path)

            # 進捗バー（完了したものから順に処理する）
            with tqdm(total=len(unique_list), desc="ダウンロード中") as pbar:
                for future in as_completed(futures):
                    url, dest_path = futures[future]
                    try:
                        success = future.result()
                        results[dest_path] = success
                        pbar.update(1)
                    except Exception as e:
                        logger.error(f"ダウンロードタスクでエラーが発生しました: {e}")
                        results[dest_path] = False
                        pbar.update(1)

        return results
