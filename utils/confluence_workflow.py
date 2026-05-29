"""Confluence Reader helper functions and compatibility CLI.

The public ``build_repository`` function now delegates orchestration to the
PocketFlow pipeline in ``confluence_reader.flow``. This module keeps the lower
level Confluence API, markdown conversion, artifact, and CLI helpers used by
the flow nodes.
"""

from __future__ import annotations

import argparse
import html
import json
import logging
import os
import re
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable
from urllib.parse import parse_qs, urljoin, urlparse

import httpx
import yaml
from bs4 import BeautifulSoup

from utils.confluence_page_tree import extract_page_id
from utils.repository import ContentPage

logger = logging.getLogger(__name__)
_QUERY_LOGGER_NAMES = ["confluence_reader"]


@dataclass
class ConfluenceAuth:
    base_url: str
    username: str
    api_token: str
    bearer_token: str = ""
    auth_type: str = "auto"
    deployment_type: str = "auto"
    verify_ssl: bool = True
    context_path: str = ""


@dataclass
class ConfluencePage:
    page_id: str
    title: str
    url: str
    storage_html: str
    version: int
    updated_at: str


@dataclass
class ConfluenceAttachment:
    attachment_id: str
    title: str
    media_type: str
    file_size: int
    download_url: str
    page_id: str


@dataclass
class PageImage:
    attachment_id: str
    placeholder_id: str
    title: str
    media_type: str
    download_url: str
    image_path: str
    caption: str = ""
    alt_text: str = ""


@dataclass
class ConfluencePageNode:
    page: ConfluencePage
    children: list["ConfluencePageNode"] = field(default_factory=list)


@dataclass
class ResumePageArtifacts:
    repo_page_id: str
    content_file: str
    master_content_file: str
    artifacts_manifest: str
    images: list[PageImage]


def _parse_env_file(path: str | Path) -> dict[str, str]:
    env: dict[str, str] = {}
    env_path = Path(path)
    if not env_path.is_file():
        return env
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            env[key.strip()] = value.strip()
    return env


def _get_env(name: str, file_values: dict[str, str], default: str = "") -> str:
    return os.getenv(name) or file_values.get(name, default)


def _normalize_base_url(raw_url: str) -> tuple[str, str]:
    url = raw_url.strip().rstrip("/")
    if not url:
        return "", ""
    parsed = urlparse(url)
    base = f"{parsed.scheme}://{parsed.netloc}"
    path = parsed.path.rstrip("/")
    if not path:
        return base, ""
    segments = [segment for segment in path.split("/") if segment]
    if segments and segments[0] in {"wiki", "confluence"}:
        return base, f"/{segments[0]}"
    return base, ""


def _parse_space_config(raw_base_url: str, raw_space_key: str) -> tuple[str, str, str]:
    base_url = raw_base_url.strip().rstrip("/")
    space_key = raw_space_key.strip()
    if not base_url:
        raise ValueError("Missing Confluence base URL")
    if not space_key:
        raise ValueError("Missing Confluence space key")
    normalized_base_url, context_path = _normalize_base_url(base_url)
    return normalized_base_url or base_url, space_key, context_path


def _parse_seed(seed_url: str) -> tuple[str, str, str | None, str | None, str]:
    parsed = urlparse(seed_url)
    if not parsed.scheme or not parsed.netloc:
        raise ValueError(f"Invalid seed URL: {seed_url}")
    match = re.search(r"(/[^/]+)?/spaces/([^/]+)/", parsed.path)
    if not match:
        page_id = extract_page_id(seed_url)
        normalized_base_url, context_path = _normalize_base_url(f"{parsed.scheme}://{parsed.netloc}{parsed.path}")
        return normalized_base_url or f"{parsed.scheme}://{parsed.netloc}", "", None, page_id, context_path
    query = parse_qs(parsed.query)
    homepage_id = query.get("homepageId", [None])[0]
    page_id = extract_page_id(seed_url) if re.search(r"/pages/(\d+)(?:/|$)", parsed.path) else None
    return f"{parsed.scheme}://{parsed.netloc}", match.group(2), homepage_id, page_id, match.group(1) or ""


def _safe_name(text: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-._")
    return cleaned or "item"


def _slugify_segment(text: str, fallback: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.strip().lower()).strip("-")
    return slug or fallback


def _log_timing(step: str, started_at: float, **extra: object) -> None:
    duration_ms = round((time.perf_counter() - started_at) * 1000, 2)
    suffix = " ".join(f"{key}={value}" for key, value in extra.items() if value is not None and value != "")
    if suffix:
        logger.info("TIMING step=%s duration_ms=%s %s", step, duration_ms, suffix)
    else:
        logger.info("TIMING step=%s duration_ms=%s", step, duration_ms)


@contextmanager
def _query_log_capture(repo_path: str):
    logs_dir = Path(repo_path).resolve() / "query_logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    log_path = logs_dir / f"{timestamp}-confluence-build.log"

    handler = logging.FileHandler(log_path, encoding="utf-8")
    handler.setLevel(logging.DEBUG)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-8s %(name)s %(message)s"))

    attached: list[logging.Logger] = []
    try:
        for logger_name in _QUERY_LOGGER_NAMES:
            target = logging.getLogger(logger_name)
            target.addHandler(handler)
            if not target.level or target.level > logging.DEBUG:
                target.setLevel(logging.DEBUG)
            attached.append(target)
        started_at = time.perf_counter()
        logger.info("BUILD_START log_path=%s", log_path)
        yield str(log_path)
    finally:
        logger.info(
            "BUILD_END log_path=%s total_duration_ms=%.2f",
            log_path,
            (time.perf_counter() - started_at) * 1000,
        )
        for target in attached:
            target.removeHandler(handler)
        handler.close()


def _resolve_confluence_url(*, base_url: str, context_path: str, raw_url: str) -> str:
    value = (raw_url or "").strip()
    if not value:
        return ""
    base_url = base_url.rstrip("/")
    context_path = context_path.rstrip("/")
    if value.startswith(("http://", "https://")):
        return value
    if value.startswith("//"):
        return f"{urlparse(base_url).scheme or 'https'}:{value}"
    if value.startswith("/download"):
        return f"{base_url}{context_path}{value}" if context_path else f"{base_url}{value}"
    if value.startswith("/wiki") or value.startswith("/confluence"):
        return f"{base_url}{value}"
    if value.startswith("/"):
        if context_path and not value.startswith(f"{context_path}/") and value != context_path:
            return f"{base_url}{context_path}{value}"
        return f"{base_url}{value}"
    join_base = f"{base_url}{context_path}/" if context_path else f"{base_url}/"
    return urljoin(join_base, value)


def _extract_plain_text(node) -> str:
    return html.unescape(node.get_text(" ", strip=True))


def _build_image_placeholder_text(image: PageImage) -> str:
    parts = [
        f"[IMAGE_REF id={image.placeholder_id}]",
        f"title={image.title}",
    ]
    if image.caption:
        parts.append(f"caption={image.caption}")
    if image.alt_text:
        parts.append(f"alt={image.alt_text}")
    return "\n".join(["```text", "IMAGE PLACEHOLDER", *parts, "```"])


def _build_image_master_text(image: PageImage) -> str:
    lines = [
        "```text",
        "IMAGE",
        f"title={image.title}",
        f"image_file={image.image_path}",
    ]
    if image.caption:
        lines.append(f"caption={image.caption}")
    if image.alt_text:
        lines.append(f"alt={image.alt_text}")
    lines.append("```")
    return "\n".join(lines)


def _html_to_markdownish(storage_html: str, *, image_placeholders: list[str] | None = None) -> str:
    soup = BeautifulSoup(storage_html, "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()
    placeholder_iter = iter(image_placeholders or [])
    lines: list[str] = []
    for node in soup.find_all(["h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "pre", "code", "table", "img", "ac:image"]):
        node_name = (node.name or "").lower()
        if node_name in {"img", "ac:image"}:
            placeholder = next(placeholder_iter, "")
            if placeholder:
                lines.append(placeholder)
            continue
        text = html.unescape(node.get_text(" ", strip=True))
        if not text:
            continue
        if node.name and node.name.startswith("h"):
            lines.append(f"{'#' * int(node.name[1])} {text}")
        elif node.name == "li":
            lines.append(f"- {text}")
        elif node.name == "pre":
            lines.append(f"```\n{text}\n```")
        else:
            lines.append(text)
    for placeholder in placeholder_iter:
        if placeholder:
            lines.append(placeholder)
    if not lines:
        return html.unescape(soup.get_text("\n", strip=True))
    deduped: list[str] = []
    previous = None
    for line in lines:
        if line != previous:
            deduped.append(line)
        previous = line
    return "\n\n".join(deduped)


def _extract_keywords(title: str, body_text: str, limit: int = 8) -> list[str]:
    words = re.findall(r"[a-z][a-z0-9_-]{2,}", f"{title} {body_text}".lower())
    stop = {
        "the", "and", "for", "with", "that", "this", "from", "into", "page",
        "pages", "space", "using", "used", "more", "have", "will", "about",
        "than", "their", "there", "they", "confluence",
    }
    keywords: list[str] = []
    for word in words:
        if word not in stop and word not in keywords:
            keywords.append(word)
            if len(keywords) >= limit:
                break
    return keywords


def _make_summary(markdown: str, limit: int = 280) -> str:
    text = re.sub(r"\s+", " ", markdown).strip()
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


def _guess_media_type_from_title(title: str) -> str:
    suffix = Path(title).suffix.lower()
    return {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".gif": "image/gif",
        ".webp": "image/webp",
        ".bmp": "image/bmp",
        ".svg": "image/svg+xml",
    }.get(suffix, "application/octet-stream")


def _extract_image_caption(node) -> str:
    caption_node = node.find(lambda t: getattr(t, "name", "").lower() == "ac:caption")
    return _extract_plain_text(caption_node) if caption_node else ""


def _iter_image_nodes(storage_html: str):
    soup = BeautifulSoup(storage_html, "html.parser")
    body = soup.body or soup
    for node in body.descendants:
        name = getattr(node, "name", None)
        if name and name.lower() in {"img", "ac:image"}:
            yield node


def _resolve_image_attachment(node, attachments_by_title: dict[str, ConfluenceAttachment]) -> ConfluenceAttachment | None:
    if getattr(node, "name", "").lower() == "img":
        return None
    attachment_node = node.find(lambda t: getattr(t, "name", "").lower() == "ri:attachment")
    if not attachment_node:
        return None
    filename = (
        attachment_node.get("ri:filename")
        or attachment_node.get("filename")
        or attachment_node.get("data-linked-resource-default-alias")
        or ""
    ).strip()
    return attachments_by_title.get(filename) if filename else None


def _normalize_max_pages(max_pages: int | None) -> int | None:
    if max_pages is None or max_pages <= 0:
        return None
    return max_pages


def _build_auth(seed_url: str, env_file: str) -> tuple[ConfluenceAuth, str, str | None, str | None]:
    started_at = time.perf_counter()
    file_values = _parse_env_file(env_file)
    configured_base_url = _get_env("APP_CONFLUENCE_BASE_URL", file_values)
    configured_space_key = _get_env("APP_CONFLUENCE_SPACE_KEY", file_values)
    configured_base_page = _get_env("APP_CONFLUENCE_BASE_PAGE", file_values) or _get_env("APP_CONFLUENCE_PAGE", file_values)
    homepage_id = None
    page_id = None

    if seed_url.strip():
        base_url, space_key, homepage_id, page_id, parsed_context_path = _parse_seed(seed_url)
    elif configured_base_url and configured_space_key:
        base_url, space_key, parsed_context_path = _parse_space_config(configured_base_url, configured_space_key)
    elif configured_base_page.strip():
        base_url, space_key, homepage_id, page_id, parsed_context_path = _parse_seed(configured_base_page)
    else:
        raise RuntimeError(
            "Missing Confluence scope configuration. Set APP_CONFLUENCE_BASE_PAGE "
            "(or APP_CONFLUENCE_PAGE), or set APP_CONFLUENCE_BASE_URL and "
            "APP_CONFLUENCE_SPACE_KEY in the environment or env file."
        )

    username = _get_env("APP_CONFLUENCE_USERNAME", file_values)
    api_token = _get_env("APP_CONFLUENCE_API_TOKEN", file_values)
    bearer_token = _get_env("APP_CONFLUENCE_PAT", file_values)
    auth_type = _get_env("APP_CONFLUENCE_AUTH_TYPE", file_values, "auto").strip().lower() or "auto"
    deployment_type = _get_env("APP_CONFLUENCE_DEPLOYMENT_TYPE", file_values, "auto").strip().lower() or "auto"
    verify_ssl = _get_env("APP_CONFLUENCE_VERIFY_SSL", file_values, "true").strip().lower() not in {"0", "false", "no", "off"}
    normalized_base_url, normalized_context_path = _normalize_base_url(base_url)
    if normalized_base_url:
        base_url = normalized_base_url
    context_path = normalized_context_path or parsed_context_path
    if not bearer_token and (not username or not api_token):
        raise RuntimeError(
            "Missing Confluence credentials. Expected either APP_CONFLUENCE_PAT "
            "or APP_CONFLUENCE_USERNAME and APP_CONFLUENCE_API_TOKEN."
        )
    auth = ConfluenceAuth(
        base_url=base_url,
        username=username,
        api_token=api_token,
        bearer_token=bearer_token,
        auth_type=auth_type,
        deployment_type=deployment_type,
        verify_ssl=verify_ssl,
        context_path=context_path,
    )
    _log_timing(
        "resolve_confluence_auth",
        started_at,
        space_key=space_key,
        auth_type=auth.auth_type,
        deployment_type=auth.deployment_type,
        context_path=auth.context_path,
    )
    return auth, space_key, homepage_id, page_id


class ConfluenceClient:
    def __init__(self, auth: ConfluenceAuth) -> None:
        self._auth = auth
        self._deployment = self._resolve_deployment_type()
        self._auth_mode = self._resolve_auth_type()
        headers = {"Accept": "application/json"}
        auth_tuple = None
        if self._auth_mode == "bearer":
            token = auth.bearer_token or auth.api_token
            if not token:
                raise RuntimeError("Bearer auth selected but no token was provided.")
            headers["Authorization"] = f"Bearer {token}"
        elif auth.bearer_token and not auth.username and not auth.api_token:
            headers["Authorization"] = f"Bearer {auth.bearer_token}"
        else:
            auth_tuple = (auth.username, auth.api_token)
        self._client = httpx.Client(
            base_url=auth.base_url,
            auth=auth_tuple,
            headers=headers,
            follow_redirects=True,
            timeout=60.0,
            verify=auth.verify_ssl,
        )

    def _resolve_deployment_type(self) -> str:
        if self._auth.deployment_type in {"cloud", "server"}:
            return self._auth.deployment_type
        return "cloud" if urlparse(self._auth.base_url).netloc.lower().endswith("atlassian.net") else "server"

    def _resolve_auth_type(self) -> str:
        if self._auth.auth_type in {"basic", "bearer"}:
            return self._auth.auth_type
        return "basic" if self._deployment == "cloud" else "bearer"

    def close(self) -> None:
        self._client.close()

    def _api_path(self, path: str) -> str:
        base_path = self._auth.context_path.rstrip("/")
        return f"{base_path}{path}" if base_path else path

    def _to_page(self, data: dict) -> ConfluencePage:
        page_id = str(data["id"])
        return ConfluencePage(
            page_id=page_id,
            title=data.get("title", "").strip() or f"Page {page_id}",
            url=_resolve_confluence_url(base_url=self._auth.base_url, context_path=self._auth.context_path, raw_url=data.get("_links", {}).get("webui", "")),
            storage_html=data.get("body", {}).get("storage", {}).get("value", ""),
            version=int(data.get("version", {}).get("number", 1)),
            updated_at=str(data.get("version", {}).get("when", "")),
        )

    def _to_attachment(self, data: dict, *, page_id: str) -> ConfluenceAttachment:
        metadata = data.get("metadata", {})
        return ConfluenceAttachment(
            attachment_id=str(data["id"]),
            title=data.get("title", "").strip() or f"attachment-{data['id']}",
            media_type=metadata.get("mediaType", "") or "",
            file_size=int(metadata.get("mediaSize", 0) or 0),
            download_url=_resolve_confluence_url(base_url=self._auth.base_url, context_path=self._auth.context_path, raw_url=data.get("_links", {}).get("download", "")),
            page_id=page_id,
        )

    def get_page(self, page_id: str) -> ConfluencePage:
        resp = self._client.get(self._api_path(f"/rest/api/content/{page_id}"), params={"expand": "body.storage,version"})
        resp.raise_for_status()
        return self._to_page(resp.json())

    def get_page_attachments(self, page_id: str, *, limit: int = 100) -> list[ConfluenceAttachment]:
        attachments: list[ConfluenceAttachment] = []
        start = 0
        while start < limit:
            batch_size = min(50, limit - start)
            resp = self._client.get(
                self._api_path(f"/rest/api/content/{page_id}/child/attachment"),
                params={"start": start, "limit": batch_size, "expand": "metadata,version"},
            )
            resp.raise_for_status()
            results = resp.json().get("results", [])
            if not results:
                break
            attachments.extend(self._to_attachment(item, page_id=page_id) for item in results)
            if len(results) < batch_size:
                break
            start += len(results)
        return attachments

    def download_bytes(self, url_or_path: str) -> bytes:
        resp = self._client.get(_resolve_confluence_url(base_url=self._auth.base_url, context_path=self._auth.context_path, raw_url=url_or_path))
        resp.raise_for_status()
        return resp.content

    def iter_space_pages(self, space_key: str, *, limit: int | None = None) -> Iterable[ConfluencePage]:
        start = 0
        normalized_limit = _normalize_max_pages(limit)
        while normalized_limit is None or start < normalized_limit:
            batch_size = 25 if normalized_limit is None else min(25, normalized_limit - start)
            resp = self._client.get(
                self._api_path("/rest/api/content/search"),
                params={"cql": f'space="{space_key}" and type=page', "limit": batch_size, "start": start, "expand": "body.storage,version"},
            )
            resp.raise_for_status()
            results = resp.json().get("results", [])
            if not results:
                break
            for item in results:
                yield self._to_page(item)
            if len(results) < batch_size:
                break
            start += len(results)

    def iter_child_pages(self, page_id: str, *, limit: int | None = None) -> Iterable[ConfluencePage]:
        start = 0
        normalized_limit = _normalize_max_pages(limit)
        while normalized_limit is None or start < normalized_limit:
            batch_size = 25 if normalized_limit is None else min(25, normalized_limit - start)
            resp = self._client.get(
                self._api_path(f"/rest/api/content/{page_id}/child/page"),
                params={"limit": batch_size, "start": start, "expand": "body.storage,version"},
            )
            resp.raise_for_status()
            results = resp.json().get("results", [])
            if not results:
                break
            for item in results:
                yield self._to_page(item)
            if len(results) < batch_size:
                break
            start += len(results)


def collect_space_pages(*, client: ConfluenceClient, space_key: str, homepage_id: str | None, max_pages: int | None) -> list[ConfluencePage]:
    pages: list[ConfluencePage] = []
    seen_ids: set[str] = set()
    normalized_limit = _normalize_max_pages(max_pages)
    if homepage_id:
        root_page = client.get_page(homepage_id)
        pages.append(root_page)
        seen_ids.add(root_page.page_id)
        queue = [root_page.page_id]
        while queue and (normalized_limit is None or len(pages) < normalized_limit):
            current_page_id = queue.pop(0)
            child_limit = None if normalized_limit is None else normalized_limit - len(pages)
            for child in client.iter_child_pages(current_page_id, limit=child_limit):
                if child.page_id in seen_ids:
                    continue
                seen_ids.add(child.page_id)
                pages.append(child)
                queue.append(child.page_id)
                if normalized_limit is not None and len(pages) >= normalized_limit:
                    break
    if normalized_limit is None or len(pages) < normalized_limit:
        for page in client.iter_space_pages(space_key, limit=normalized_limit):
            if page.page_id not in seen_ids:
                seen_ids.add(page.page_id)
                pages.append(page)
                if normalized_limit is not None and len(pages) >= normalized_limit:
                    break
    return pages


def collect_page_tree(
    *,
    client: ConfluenceClient,
    space_key: str,
    homepage_id: str | None,
    root_page_id: str | None,
    max_pages: int | None,
) -> list[ConfluencePageNode]:
    normalized_limit = _normalize_max_pages(max_pages)
    counter = {"count": 0}
    built_ids: set[str] = set()

    def build_subtree(page: ConfluencePage) -> ConfluencePageNode:
        counter["count"] += 1
        built_ids.add(page.page_id)
        node = ConfluencePageNode(page=page)
        if normalized_limit is not None and counter["count"] >= normalized_limit:
            return node
        child_limit = None if normalized_limit is None else normalized_limit - counter["count"]
        for child in client.iter_child_pages(page.page_id, limit=child_limit):
            if child.page_id in built_ids:
                continue
            if normalized_limit is not None and counter["count"] >= normalized_limit:
                break
            node.children.append(build_subtree(child))
        return node

    roots: list[ConfluencePageNode] = []
    anchor_page_id = root_page_id or homepage_id
    if anchor_page_id:
        roots.append(build_subtree(client.get_page(anchor_page_id)))
    if roots:
        return roots
    return [
        ConfluencePageNode(page=page)
        for page in collect_space_pages(
            client=client,
            space_key=space_key,
            homepage_id=None,
            max_pages=normalized_limit,
        )
    ]


def _download_page_images(
    *,
    client: ConfluenceClient,
    page: ConfluencePage,
    page_slug: str,
    repo_root: Path,
    max_attachments_per_page: int,
) -> list[PageImage]:
    started_at = time.perf_counter()
    attachments = client.get_page_attachments(page.page_id, limit=max_attachments_per_page)
    image_attachments = [attachment for attachment in attachments if attachment.media_type.lower().startswith("image/")]
    attachments_by_title = {attachment.title: attachment for attachment in image_attachments}
    assets_dir = repo_root / "assets" / page_slug
    images_dir = assets_dir / "images"
    images_dir.mkdir(parents=True, exist_ok=True)

    results: list[PageImage] = []
    seen_downloads: set[str] = set()
    inline_index = 0

    for node in _iter_image_nodes(page.storage_html):
        attachment = _resolve_image_attachment(node, attachments_by_title)
        caption = _extract_image_caption(node)
        alt_text = (node.get("ac:alt") or node.get("alt") or "").strip()

        if attachment is None:
            src = (node.get("src") or "").strip()
            if not src:
                continue
            inline_index += 1
            attachment = ConfluenceAttachment(
                attachment_id=f"inline-{page.page_id}-{inline_index}",
                title=Path(urlparse(src).path).name or f"inline-image-{inline_index}",
                media_type=_guess_media_type_from_title(src),
                file_size=0,
                download_url=_resolve_confluence_url(base_url=client._auth.base_url, context_path=client._auth.context_path, raw_url=src),
                page_id=page.page_id,
            )

        if not attachment.download_url or attachment.download_url in seen_downloads:
            continue
        seen_downloads.add(attachment.download_url)

        image_suffix = Path(attachment.title).suffix or ".img"
        image_path = images_dir / f"{_safe_name(attachment.attachment_id)}-{_safe_name(attachment.title)}{image_suffix if image_suffix.startswith('.') else '.' + image_suffix}"
        placeholder_id = f"{page_slug}-image-{len(results) + 1:02d}"

        try:
            raw_bytes = client.download_bytes(attachment.download_url)
            image_path.write_bytes(raw_bytes)
        except Exception:
            logger.warning("Failed to download image %s for page %s", attachment.download_url, page.page_id, exc_info=True)
            continue

        results.append(
            PageImage(
                attachment_id=attachment.attachment_id,
                placeholder_id=placeholder_id,
                title=attachment.title,
                media_type=attachment.media_type,
                download_url=attachment.download_url,
                image_path=str(image_path.relative_to(repo_root).as_posix()),
                caption=caption,
                alt_text=alt_text,
            )
        )
    _log_timing("download_page_images", started_at, page_id=page.page_id, page_slug=page_slug, images=len(results))
    return results


def _write_page_artifacts_manifest(*, repo_root: Path, page_slug: str, page: ConfluencePage, images: list[PageImage]) -> str:
    manifest_dir = repo_root / "page_artifacts"
    manifest_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = manifest_dir / f"{page_slug}.json"
    payload = {
        "source_page_id": page.page_id,
        "source_page_title": page.title,
        "source_page_url": page.url,
        "assets_dir": f"assets/{page_slug}",
        "images": [
            {
                "attachment_id": item.attachment_id,
                "placeholder_id": item.placeholder_id,
                "title": item.title,
                "media_type": item.media_type,
                "download_url": item.download_url,
                "image_path": item.image_path,
                "caption": item.caption,
                "alt_text": item.alt_text,
            }
            for item in images
        ],
    }
    manifest_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return str(manifest_path.relative_to(repo_root).as_posix())


def _serialize_frontmatter(meta: dict, body: str) -> str:
    frontmatter = yaml.dump(meta, default_flow_style=False, sort_keys=False).rstrip("\n")
    return f"---\n{frontmatter}\n---\n{body}"


def _write_master_content(*, repo_root: Path, page: ContentPage) -> str:
    master_content_dir = repo_root / "master" / "content"
    master_content_dir.mkdir(parents=True, exist_ok=True)
    file_path = master_content_dir / f"{page.id}.md"
    file_path.write_text(
        _serialize_frontmatter(
            {
                "url": page.url,
                "title": page.title,
                "crawled_at": page.crawled_at,
                "section_id": page.section_id,
            },
            page.markdown,
        ),
        encoding="utf-8",
    )
    return str(file_path.relative_to(repo_root).as_posix())


def _parse_repo_page_number(repo_page_id: str) -> int:
    match = re.fullmatch(r"page-(\d+)", repo_page_id.strip())
    return int(match.group(1)) if match else 0


def _load_resume_state(repo_root: Path) -> dict[str, ResumePageArtifacts]:
    manifest_path = repo_root / "confluence_manifest.json"
    if not manifest_path.is_file():
        return {}

    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        logger.warning("Ignoring invalid resume manifest at %s", manifest_path)
        return {}

    results: dict[str, ResumePageArtifacts] = {}
    for entry in payload.get("pages", []):
        page_id = str(entry.get("page_id", "")).strip()
        repo_page_id = str(entry.get("repo_page_id", "")).strip()
        content_file = str(entry.get("content_file", "")).strip()
        master_content_file = str(entry.get("master_content_file", "")).strip()
        artifacts_manifest = str(entry.get("artifacts_manifest", "")).strip()
        if not page_id or not repo_page_id or not content_file or not artifacts_manifest:
            continue

        content_path = repo_root / content_file
        artifacts_path = repo_root / artifacts_manifest
        master_path = repo_root / master_content_file if master_content_file else None
        if not content_path.is_file() or not artifacts_path.is_file():
            continue
        if master_path is not None and not master_path.is_file():
            continue

        try:
            artifacts_payload = json.loads(artifacts_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            logger.warning("Ignoring invalid page artifacts manifest at %s", artifacts_path)
            continue

        images = [
            PageImage(
                attachment_id=str(item.get("attachment_id", "")),
                placeholder_id=str(item.get("placeholder_id", "")),
                title=str(item.get("title", "")),
                media_type=str(item.get("media_type", "")),
                download_url=str(item.get("download_url", "")),
                image_path=str(item.get("image_path", "")),
                caption=str(item.get("caption", "")),
                alt_text=str(item.get("alt_text", "")),
            )
            for item in artifacts_payload.get("images", [])
        ]
        results[page_id] = ResumePageArtifacts(
            repo_page_id=repo_page_id,
            content_file=content_file,
            master_content_file=master_content_file,
            artifacts_manifest=artifacts_manifest,
            images=images,
        )
    return results


def build_repository(
    *,
    seed_url: str,
    repo_path: str,
    env_file: str = ".env",
    page_links: str = "",
    max_pages: int = 0,
    max_attachments_per_page: int = 25,
    resume_existing: bool = True,
) -> dict:
    from confluence_reader.flow import create_confluence_reader_flow
    from utils.confluence_models import ConfluenceIndexerRequest

    request = ConfluenceIndexerRequest(
        repo_path=repo_path,
        seed_url=seed_url,
        page_links=page_links,
        env_file=env_file,
        max_pages=max_pages,
        max_attachments_per_page=max_attachments_per_page,
        resume_existing=resume_existing,
    )
    request.validate()
    shared = {
        "request": request,
        "enrich_content_max_tokens": 1500,
    }
    try:
        create_confluence_reader_flow().run(shared)
        return dict(shared["result"])
    finally:
        client = shared.get("client")
        if client is not None:
            client.close()


def _parse_args() -> argparse.Namespace:
    file_values = _parse_env_file(".env")
    parser = argparse.ArgumentParser(description="Build an indexer-compatible repository directly from Confluence REST API pages.")
    parser.add_argument("--seed-url", default=_get_env("APP_CONFLUENCE_BASE_PAGE", file_values) or _get_env("APP_CONFLUENCE_PAGE", file_values), help="Optional fallback Confluence page/space URL. Not required when APP_CONFLUENCE_BASE_PAGE or APP_CONFLUENCE_BASE_URL/APP_CONFLUENCE_SPACE_KEY are configured.")
    parser.add_argument("--page-links", default="", help="One or more Confluence page URLs separated by semicolons. Each page and its descendants will be indexed.")
    parser.add_argument("--repo", required=True, help="Output repository path.")
    parser.add_argument("--env-file", default=".env", help="Env file containing Confluence creds.")
    parser.add_argument("--max-pages", type=int, default=0, help="Maximum pages to fetch from the configured base page tree. Use 0 to ingest the full subtree.")
    parser.add_argument("--max-attachments-per-page", type=int, default=25, help="Maximum attachments to inspect per page.")
    parser.add_argument("--fresh", action="store_true", help="Ignore any existing local Confluence repo state and rebuild from scratch.")
    parser.add_argument("--verbose", "-v", action="store_true", help="Enable debug logging.")
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(asctime)s  %(levelname)-8s  %(name)s  %(message)s")
    with _query_log_capture(args.repo) as log_path:
        result = build_repository(
            seed_url=args.seed_url,
            repo_path=args.repo,
            env_file=args.env_file,
            page_links=args.page_links,
            max_pages=args.max_pages,
            max_attachments_per_page=args.max_attachments_per_page,
            resume_existing=not args.fresh,
        )
        result["log_path"] = log_path
    print("Confluence repository build complete")
    print(f"Repository:      {result['repo_path']}")
    print(f"Space key:       {result['space_key']}")
    print(f"Pages written:   {result['pages_written']}")
    print(f"New pages:       {result['new_pages_written']}")
    print(f"Resumed pages:   {result['pages_reused']}")
    print(f"Images handled:  {result['images_processed']}")
    print(f"Build log:       {result['log_path']}")


if __name__ == "__main__":
    main()
