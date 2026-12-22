"""A Figma link as text (docs/specs/35 §10.1): the frames and the words on them, through the
Figma REST API with the token of FIGMA_TOKEN. Nothing is drawn and nothing is written there."""

import json
import re
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs, quote, urlsplit

import httpx

API = "https://api.figma.com/v1"
MAX_BYTES = 40 * 1024 * 1024
TIMEOUT_S = 45.0
ATTEMPTS = 3
MAX_WAIT_S = 20.0  # the longest Retry-After waited for
MAX_CHARS = 300_000
FRAMES = frozenset({"FRAME", "COMPONENT", "COMPONENT_SET", "SECTION", "INSTANCE"})
MAX_DEPTH = 60


class FigmaError(ValueError):
    """Why the design was not read; shown to the user."""


def parse(url: str) -> tuple[str, str | None] | None:
    """(file key, node id) of a Figma design link; None for any other link."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not (host == "figma.com" or host == "www.figma.com"):
        return None
    m = re.match(r"^/(?:file|design|proto)/([A-Za-z0-9]{10,64})(?:/|$)", parts.path)
    if m is None:
        return None
    node = parse_qs(parts.query).get("node-id", [""])[0].replace("-", ":")
    return m.group(1), node if re.fullmatch(r"I?\d+:\d+(;\d+:\d+)*", node) else None


def fetch(
    url: str,
    token: str,
    *,
    transport: httpx.BaseTransport | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[str, str]:
    """(title, Markdown outline) of the design or of the one frame the link names."""
    target = parse(url)
    if target is None:
        raise FigmaError("link Figma không hợp lệ: dùng link tới file hoặc frame")
    if not token:
        raise FigmaError("chưa cấu hình FIGMA_TOKEN: tải ảnh chụp hoặc file HTML thay cho link")
    key, node = target
    path = f"/files/{key}/nodes?ids={quote(node, safe='')}" if node else f"/files/{key}"
    with httpx.Client(
        headers={"X-Figma-Token": token}, timeout=TIMEOUT_S, transport=transport
    ) as http:
        data = _get(http, API + path, sleep)
    title = str(data.get("name") or "Figma")[:200]
    if node:
        found = (data.get("nodes") or {}).get(node) or {}
        root = found.get("document")
        if not isinstance(root, dict):
            raise FigmaError("không thấy frame này trong file Figma")
        title = f"{title} · {root.get('name') or ''}".strip(" ·")[:200]
    else:
        root = data.get("document") or {}
    text = outline(root)
    if not text:
        raise FigmaError("bản thiết kế không có chữ nào để đọc: tải ảnh chụp thay cho link")
    return title, text


def _get(http: httpx.Client, url: str, sleep: Callable[[float], None]) -> dict[str, Any]:
    for attempt in range(1, ATTEMPTS + 1):
        wait = 2.0 * attempt
        try:
            with http.stream("GET", url) as response:
                if response.status_code == 200:
                    body = bytearray()
                    for chunk in response.iter_bytes():
                        body.extend(chunk)
                        if len(body) > MAX_BYTES:
                            raise FigmaError("file Figma quá lớn: dùng link tới từng frame")
                    try:
                        out = json.loads(bytes(body))
                    except ValueError:
                        raise FigmaError("Figma trả về dữ liệu lạ") from None
                    return out if isinstance(out, dict) else {}
                if response.status_code in (401, 403):
                    raise FigmaError("token Figma không đọc được file này")
                if response.status_code == 404:
                    raise FigmaError("không thấy file Figma này")
                if response.status_code != 429 and response.status_code < 500:
                    raise FigmaError(f"Figma báo lỗi {response.status_code}")
                after = response.headers.get("Retry-After", "")
                if after.isdigit():
                    wait = float(after)
                error = f"Figma đang bận ({response.status_code}); thử lại sau"
        except httpx.HTTPError as exc:
            error = f"không kết nối được Figma ({exc.__class__.__name__})"
        if attempt == ATTEMPTS or wait > MAX_WAIT_S:
            raise FigmaError(error)
        sleep(wait)
    raise FigmaError("không đọc được Figma")  # unreachable


def outline(root: dict[str, Any]) -> str:
    """Pages, frames and their words in the order of the layers; hidden layers left out. The
    outer frames are headings, inner ones only group their words."""
    lines: list[str] = []
    size = 0
    # (node, how many titled ancestors); a stack, for designs nest deeply.
    stack: list[tuple[dict[str, Any], int, int]] = [(root, 0, 0)]
    while stack and size < MAX_CHARS:
        node, level, depth = stack.pop()
        if node.get("visible") is False or depth > MAX_DEPTH:
            continue
        kind, name = node.get("type"), " ".join(str(node.get("name") or "").split())[:200]
        line = ""
        if kind == "TEXT":
            words = " ".join(str(node.get("characters") or "").split())
            line = f"- {words}" if words else ""
        elif kind == "CANVAS" or (kind in FRAMES and level < 3):
            line = "\n" + "#" * (level + 2) + f" {name}"
            level += 1
        if line and (not lines or lines[-1] != line):  # repeated labels of a list, once
            lines.append(line)
            size += len(line) + 1
        children = [c for c in node.get("children") or [] if isinstance(c, dict)]
        stack.extend((c, level, depth + 1) for c in reversed(children))
    if not any(line.startswith("- ") for line in lines):
        return ""
    return "\n".join(lines).strip()[:MAX_CHARS]
