"""릴스·스레드·쇼츠 게시 (카드뉴스봇 Pipeline.publish를 본뜬 일회성 버전).

- 카드뉴스봇의 발행 이력 DB(cardbot.db)는 쓰지 않는다. 기록은 이 저장소 data 브랜치의
  posts/<id>/published.json 과 log.jsonl 에만 남는다 → 카드뉴스봇 '오늘 이미 게시' 판단에 영향 없음.
- 이미 게시된 플랫폼은 건너뛴다 (실패한 것만 다시 돌리면 됨).
- 인스타·스레드는 공개 URL에서 파일을 가져가므로, 먼저 data 브랜치 media/ 에 올린다.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

from .hosting import GitHubHost
from .frames import images_for_threads
from .publishers import ReelsPublisher, ThreadsPublisher
from .spec import DEFAULT_ACCOUNT, IG_CAPTION_MAX, THREADS_MAX, Spec, hashtags

log = logging.getLogger(__name__)

IG_BASE = "https://graph.instagram.com/v23.0"
THREADS_BASE = "https://graph.threads.net/v1.0"


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, "").strip() or default


def account_env(account: str):
    """계정별 환경변수 읽기.

    economypub(기본)은 기존 이름(IG_USER_ID …)을, superabba는 SUPERABBA_ 접두사 이름만 읽는다.
    superabba 값이 비어 있어도 economypub 값으로 대신 올리지 않는다 (계정이 섞이면 안 됨).
    구글 OAuth 클라이언트(YOUTUBE_CLIENT_ID/SECRET)는 앱이라 두 계정이 같이 쓴다.
    """
    prefix = "" if account == "economypub" else "SUPERABBA_"

    def get(name: str, default: str = "") -> str:
        return env(prefix + name, default)

    return get


def make_publishers(platforms: list[str], privacy: str, account: str = "economypub") -> list:
    get = account_env(account)
    pubs = []
    for p in platforms:
        if p == "reels":
            pubs.append(ReelsPublisher(get("IG_USER_ID"), get("IG_ACCESS_TOKEN"), IG_BASE))
        elif p == "threads":
            pubs.append(ThreadsPublisher(get("THREADS_USER_ID"), get("THREADS_ACCESS_TOKEN"), THREADS_BASE))
        elif p == "youtube":
            from .youtube import YouTubePublisher

            channel_id = get("YOUTUBE_CHANNEL_ID")
            channel_title = ""
            if account == "superabba" and not channel_id:
                # 채널 ID를 안 넣었으면 채널 이름으로라도 확인한다 (엉뚱한 채널에 올리는 것 방지)
                channel_title = env("SUPERABBA_YOUTUBE_CHANNEL_TITLE", "슈퍼아빠")
            # 구글 OAuth 앱: 계정 전용 클라이언트가 있으면 그것, 없으면 공용(앱이라 계정과 무관)
            pubs.append(YouTubePublisher(
                get("YOUTUBE_CLIENT_ID") or env("YOUTUBE_CLIENT_ID"),
                get("YOUTUBE_CLIENT_SECRET") or env("YOUTUBE_CLIENT_SECRET"), get("YOUTUBE_REFRESH_TOKEN"),
                channel_id, privacy, env("YOUTUBE_CATEGORY", "27"), False, channel_title=channel_title,
            ))
    return pubs


def with_credit(text: str, folder: Path, limit: int) -> str:
    """render가 남긴 music.json에 출처 표기(CC BY 곡)가 있으면 글 끝에 붙인다. 넘치면 본문을 줄인다."""
    path = folder / "music.json"
    line = json.loads(path.read_text(encoding="utf-8")).get("credit", "") if path.exists() else ""
    if not line:
        return text[:limit]
    room = limit - len(line) - 2
    body = text if len(text) <= room else text[:room - 1].rstrip() + "…"
    return f"{body}\n\n{line}"


def make_host() -> GitHubHost:
    return GitHubHost(env("GITHUB_TOKEN"), env("GITHUB_REPO"), env("DATA_BRANCH", "data"), "media")


def publish(spec: Spec, platforms: list[str] | None = None, publishers=None, host=None,
            log_path: Path | None = None) -> tuple[dict, list[str]]:
    """(published.json 내용, 실패 목록) 반환."""
    folder = spec.folder
    meta_path = folder / "published.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}

    def save():
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    # 한 게시물은 한 계정에만: 이미 다른 계정으로 일부가 올라갔으면 중단한다 (경제주막·슈퍼아빠로 나뉘면 안 됨)
    posted_account = meta.get("account") or (DEFAULT_ACCOUNT if meta.get("posts") else "")
    if posted_account and posted_account != spec.account:
        raise ValueError(
            f"이 게시물은 이미 {posted_account} 계정으로 일부 게시됐는데 spec.json의 account는 {spec.account}입니다 — "
            "계정을 되돌리거나 새 게시물(새 id)로 올리세요"
        )
    meta["account"] = spec.account

    platforms = platforms or spec.platforms
    privacy = spec.youtube_privacy or env("YOUTUBE_PRIVACY", "public")
    pubs = publishers if publishers is not None else make_publishers(platforms, privacy, spec.account)
    pending = [p for p in pubs if p.name not in meta.get("posts", {})]
    if not pending:
        log.info("모든 플랫폼에 이미 게시됨")
        return meta, []

    reel, cover = folder / "reel.mp4", folder / "reel_cover.jpg"
    made = folder / "render_account.json"
    if made.exists():
        info = json.loads(made.read_text(encoding="utf-8"))
        if info.get("account") != spec.account or info.get("handle") != spec.handle:
            raise ValueError(
                f"reel.mp4는 {info.get('account')}({info.get('handle')})로 만든 영상인데 지금 spec은 "
                f"{spec.account}({spec.handle})입니다 — action을 render-publish로 다시 만들어 올리세요"
            )
    slides = images_for_threads(folder)  # 영상 장면 캡처(frame_*.jpg)가 있으면 그것, 없으면 슬라이드
    if any(getattr(p, "needs_video", False) or getattr(p, "needs_video_file", False) for p in pending):
        if not reel.exists():
            raise FileNotFoundError("reel.mp4가 없습니다 — 먼저 render 하세요")
    if any(p.name == "threads" for p in pending) and len(slides) < 2:
        raise FileNotFoundError("스레드에 올릴 이미지(frame_*.jpg 또는 slide_*.jpg)가 2장 이상 필요합니다 — 먼저 render 하세요")

    # 공개 URL 만들기 (필요한 것만, 이미 올렸으면 재사용)
    stale = [u.rsplit("/", 1)[-1] for u in meta.get("image_urls") or []] != [p.name for p in slides]  # 슬라이드→캡처로 바뀐 경우
    if any(p.name == "threads" for p in pending) and (not meta.get("image_urls") or stale):
        host = host or make_host()
        meta["image_urls"] = host.upload(slides, spec.id)
        save()
    if any(getattr(p, "needs_video", False) for p in pending) and not meta.get("video_urls"):
        host = host or make_host()
        video_url, cover_url = host.upload([reel, cover], spec.id)
        meta["video_urls"] = host.candidates(video_url)
        meta["reel_cover_url"] = cover_url
        save()

    assets = {k: meta.get(k) for k in ("image_urls", "video_urls", "reel_cover_url")}
    assets["video_path"] = str(reel) if reel.exists() else None
    assets["title"] = spec.title
    assets["hashtags"] = hashtags(spec.caption)

    failures = []
    for pub in pubs:
        if pub.name in meta.get("posts", {}):
            log.info("%s: 이미 게시됨, 건너뜀", pub.name)
            continue
        if pub.name == "threads":  # 스레드는 사진 슬라이드라 음악이 없다 → 출처 표기 없음
            text = spec.threads[:THREADS_MAX]
        else:
            text = with_credit(spec.caption, folder, IG_CAPTION_MAX)
        try:
            res = pub.publish(assets, text)
        except Exception as e:  # 한 플랫폼이 실패해도 나머지는 진행
            log.error("%s 게시 실패: %s", pub.name, e)
            meta.setdefault("errors", {})[pub.name] = str(e)
            failures.append(f"{pub.name}: {e}")
            save()
            continue
        log.info("%s 게시 완료: %s", pub.name, res.permalink or res.media_id)
        meta.setdefault("posts", {})[pub.name] = {"media_id": res.media_id, "permalink": res.permalink}
        meta.get("errors", {}).pop(pub.name, None)
        save()
        if log_path:
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps({
                    "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "id": spec.id, "title": spec.title, "platform": pub.name,
                    "media_id": res.media_id, "permalink": res.permalink,
                }, ensure_ascii=False) + "\n")
    if not meta.get("errors"):
        meta.pop("errors", None)
        save()
    return meta, failures
