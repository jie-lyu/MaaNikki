"""The code list and the result classification of 兑换码 for the Android client (android.redeem), copied from upstream.

The old stack's android.redeem imported daily.redeem_codes (collect_candidate_codes, _classify_hint) and read the
task's options through daily.runtime.parameters. Both modules carry desktop paths (the Win32 clipboard, ctypes,
upstream's Runtime), so an Android run must not load them (docs/android-on-upstream-design.md 2.2(b)). The pure
functions it needs are copied here unchanged: from agent/daily/redeem_codes.py the public code sources, their
parsing, the candidate collection and the result classification; from agent/data_paths.py the hot-update overlay
lookup the local catalog reads through (data_paths is outside the modules an Android run loads): its slot check as
upstream has it, and the old stack's two-root resolver (_roots, active_overlay_dir, data_path: the slot under the
writable data root, bundled files under the install root; upstream's takes one root for both, which would miss a
slot in a separate data root). Every copied definition is identical, character for character, to its source
(scripts/test_android_tasks.py compares them by name, so a change upstream shows as a failing test). android.redeem reads the task's options with
upstream's client_config.node_action_params, which is what daily.runtime.parameters is (an alias).

Not copied: the desktop class RedeemCodes, the clipboard, the error-band statistics, AccountState and the adventure
report (the Android flow keeps its own per-account record, android.redeem.Record).
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import urllib.error
import urllib.request

from account_state import GAME_TIMEZONE
from android.paths import DATA_ROOT, RESOURCE_ROOT

# The root upstream's _load_local_catalog_codes passes to data_path (daily.settings.ROOT there). None here: the old
# stack's data_path (below) then looks for the hot-update slot under the writable data root (DATA_ROOT: the client's
# MAANIKKI_DATA_DIR, or the runner's) and for bundled files under the install root (RESOURCE_ROOT), as the old stack's
# redeem code list did (it called data_path without a root). P4 review round 1, finding 5.
ROOT = None

# Copied from agent/daily/redeem_codes.py (the code sources and the classification patterns).
BILIWIKI_REDEEM_URL = (
    "https://wiki.biligame.com/wxnn/api.php"
    "?action=parse&page=%E5%85%91%E6%8D%A2%E7%A0%81%E5%90%88%E9%9B%86&prop=wikitext&format=json"
)
QQBOT_REDEEM_URL = "https://qqbot.maanikki.cn/v1/redeem-codes"
_CODE_TOKEN_RE = re.compile(r"^[A-Za-z0-9\u4e00-\u9fff.]{3,32}$")
_SUBOBJECT_RE = re.compile(r"\{\{#subobject:[^|}]*\|([^}]+)\}\}")
_COOLDOWN_RE = re.compile(r"频繁|稍后|冷却|太快|间隔|请勿重复")
_USED_RE = re.compile(r"已使用|已被使用|已兑换|已领取|使用过|领取过|兑换过|上限|同批次|同类型|重复领取")
_EXPIRED_RE = re.compile(r"过期|失效|不在有效期|已结束|不存在|无效|错误|未开启|无法使用|不正确|未激活")


# Copied from agent/data_paths.py (the hot-update overlay's slot check; the same in upstream and the old stack).
_SLOT_RE = re.compile(r"^[A-Za-z0-9._-]{1,40}$")
_REQUIRED_OVERLAY_FILES = (
    "resource/data/wardrobe_scoring.json",
    "resource/data/blessing_catalog.json",
    "resource/data/crafting_catalog.json",
    "resource/data/xinghai_rotation.json",
    "resource/navigation/materials_catalog_v1.json",
    "resource/model/wardrobe/labels.json",
    "resource/model/wardrobe/parts.json",
    "resource/model/wardrobe/coverage.json",
    "resource/model/wardrobe/model-contract.json",
    "resource/model/backpack/catalog.json",
    "resource/model/backpack/icons.npz",
    "resource/model/rejuvenate/categories.json",
    "resource/model/rejuvenate/icons.npz",
    "resource/model/blessing_identity.json",
    "resource/model/blessing_identity.onnx",
    "resource/model/blessing_badge.json",
    "resource/model/blessing_badge.onnx",
    "resource/model/blessing_badge.npz",
    "resource/model/blessing_level.json",
    "resource/model/blessing_level.onnx",
)


def _slot_complete(slot_dir: Path) -> bool:
    return slot_dir.is_dir() and all((slot_dir / rel).is_file() for rel in _REQUIRED_OVERLAY_FILES)


# Copied from the old stack's agent/data_paths.py (5fee6e53): the slot from the data root, bundled files from the
# install root (P4 review round 1, finding 5).
def _roots(root, data_root, resource_root) -> tuple[Path, Path]:
    # A single positional root keeps the old meaning: both overlay and built-in files live there.
    data_root = data_root if data_root is not None else (root if root is not None else DATA_ROOT)
    resource_root = resource_root if resource_root is not None else (root if root is not None else RESOURCE_ROOT)
    return Path(data_root), Path(resource_root)


def active_overlay_dir(root: Path | None = None, *, data_root: Path | None = None,
                       resource_root: Path | None = None) -> Path | None:
    """The hot-update slot under the data root, if complete and not older than the built-in data."""
    data_root, resource_root = _roots(root, data_root, resource_root)
    env_slot = os.environ.get("PI_MAANIKKI_DATA_OVERLAY", "").strip()
    if env_slot:
        candidate = Path(env_slot)
        if _slot_complete(candidate):
            return candidate

    active_file = data_root / "data_overlay" / "active.json"
    if not active_file.is_file():
        return None
    try:
        record = json.loads(active_file.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    slot = str(record.get("slot") or "")
    if record.get("schema_version") != 1 or not _SLOT_RE.fullmatch(slot) or ".." in slot:
        return None
    candidate = data_root / "data_overlay" / "slots" / slot
    if not _slot_complete(candidate):
        return None

    builtin_ws = resource_root / "resource/data/wardrobe_scoring.json"
    if builtin_ws.is_file():
        try:
            ws = json.loads(builtin_ws.read_text(encoding="utf-8-sig"))
            b_ver = str(ws.get("version") or "")
            b_cnt = len(ws.get("game_items") or {})
            o_ver = str(record.get("wardrobe_version") or "")
            o_cnt = int(record.get("game_items") or 0)
            if (b_ver and o_ver and b_ver > o_ver) or b_cnt > o_cnt:
                return None
        except (OSError, ValueError, TypeError):
            pass
    return candidate


def data_path(rel_path: str, root: Path | None = None, *, data_root: Path | None = None,
              resource_root: Path | None = None) -> Path:
    """rel_path from the active overlay when present there, otherwise from the resource root."""
    data_root, resource_root = _roots(root, data_root, resource_root)
    clean = rel_path.replace("\\", "/").lstrip("./")
    overlay = active_overlay_dir(data_root=data_root, resource_root=resource_root)
    if overlay is not None:
        candidate = overlay / clean
        if candidate.exists():
            return candidate
    return resource_root / clean


# Copied from agent/daily/redeem_codes.py (the sources, the collection and the classification).
def _parse_expiry(value) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), tz=timezone.utc).astimezone(GAME_TIMEZONE)
    text = str(value).strip()
    if not text:
        return None
    m = re.fullmatch(
        r"(\d{4})[/-](\d{1,2})[/-](\d{1,2})(?:[T\s/-]+(\d{1,2}):(\d{2})(?::(\d{2}))?)?(.*)",
        text,
    )
    if m:
        y, mo, d, hh, mm, ss, rest = m.groups()
        date_part = f"{y}-{int(mo):02d}-{int(d):02d}"
        if hh is None:
            time_part = "23:59:59"
        else:
            sec = f":{ss}" if ss is not None else ":00"
            time_part = f"{int(hh):02d}:{mm}{sec}"
        text = f"{date_part}T{time_part}{rest.strip()}"
    else:
        text = text.replace("/", "-").replace(" ", "T")
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            text += "T23:59:59+08:00"
    if not re.search(r"(?:Z|[+-]\d{2}:?\d{2})$", text, re.IGNORECASE):
        text += "+08:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt.astimezone(GAME_TIMEZONE) if dt.tzinfo else dt.replace(tzinfo=GAME_TIMEZONE)


def _fetch_json(url: str, timeout: float = 4.5) -> dict:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "MaaNikki/1.0", "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _fetch_biliwiki_codes(now: datetime) -> tuple[list[str], set[str]]:
    data = _fetch_json(BILIWIKI_REDEEM_URL, timeout=4.5)
    wikitext = str(data.get("parse", {}).get("wikitext", {}).get("*", "") or "")
    active: list[str] = []
    expired: set[str] = set()
    for match in _SUBOBJECT_RE.finditer(wikitext):
        fields: dict[str, str] = {}
        for part in match.group(1).split("|"):
            if "=" not in part:
                continue
            k, v = part.split("=", 1)
            fields[k.strip()] = v.strip()
        if fields.get("平台") != "国服":
            continue
        code = fields.get("兑换码", "").strip()
        if not code or any(ch.isspace() for ch in code):
            continue
        exp = _parse_expiry(fields.get("期限"))
        if exp is not None and exp <= now:
            expired.add(code.lower())
        else:
            active.append(code)
    return active, expired


def _fetch_qqbot_codes(now: datetime, known_expired: set[str]) -> list[str]:
    data = _fetch_json(QQBOT_REDEEM_URL, timeout=4.5)
    now_ts = now.timestamp()
    found: list[str] = []
    for item in data.get("codes") or []:
        if not isinstance(item, dict):
            continue
        code = str(item.get("code") or "").strip()
        if not code or any(ch.isspace() for ch in code):
            continue
        if code.lower() in known_expired:
            continue
        exp = _parse_expiry(item.get("expires_at"))
        if exp is not None:
            if exp <= now:
                known_expired.add(code.lower())
                continue
        else:
            pub = item.get("published_at")
            if isinstance(pub, (int, float)) and pub > 0 and (now_ts - float(pub)) > 30 * 86400:
                continue
        found.append(code)
    return found


def _load_local_catalog_codes(now: datetime, known_expired: set[str]) -> list[str]:
    path = data_path("resource/data/redeem_codes.json", ROOT)
    if not path.is_file():
        return []
    try:
        doc = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    found: list[str] = []
    for item in doc.get("codes") or []:
        if not isinstance(item, dict):
            continue
        code = str(item.get("code") or "").strip()
        if not code or any(ch.isspace() for ch in code):
            continue
        if code.lower() in known_expired:
            continue
        exp = _parse_expiry(item.get("expires_at"))
        if exp is not None and exp <= now:
            known_expired.add(code.lower())
            continue
        found.append(code)
    return found


def parse_extra_codes(raw: str) -> list[str]:
    tokens = re.split(r"[,，;；\s]+", str(raw or "").strip())
    result: list[str] = []
    for tok in tokens:
        cleaned = tok.strip().strip("「」『』【】\"'`<>()")
        if (
            cleaned
            and _CODE_TOKEN_RE.fullmatch(cleaned)
            and not re.fullmatch(r"[\d.]+", cleaned)
            and not re.search(r"(?<!\d)\.|\.(?!\d)", cleaned)
        ):
            result.append(cleaned)
    return result


def collect_candidate_codes(
    *,
    online: bool = True,
    extra_raw: str = "",
    now: datetime | None = None,
    log=None,
) -> list[tuple[str, bool]]:
    """Return deduplicated ``(code, is_manual)`` tuples ordered by freshness."""
    current = (now or datetime.now(timezone.utc)).astimezone(GAME_TIMEZONE)
    known_expired: set[str] = set()
    auto_codes: list[str] = []

    if online:
        try:
            wiki_active, wiki_expired = _fetch_biliwiki_codes(current)
            known_expired.update(wiki_expired)
            auto_codes.extend(wiki_active)
        except (OSError, urllib.error.URLError, ValueError) as error:
            if log:
                log(f"兑换码同步：百科列表暂时不可用（{error}），继续尝试其他来源。", detail=True)

        try:
            auto_codes.extend(_fetch_qqbot_codes(current, known_expired))
        except (OSError, urllib.error.URLError, ValueError) as error:
            if log:
                log(f"兑换码同步：实时公告源暂时不可用（{error}），继续读取本地清单。", detail=True)

    auto_codes.extend(_load_local_catalog_codes(current, known_expired))

    ordered: list[tuple[str, bool]] = []
    seen: set[str] = set()
    for code in auto_codes:
        key = code.lower()
        if key in seen or key in known_expired:
            continue
        seen.add(key)
        ordered.append((code, False))
    for code in parse_extra_codes(extra_raw):
        key = code.lower()
        if key in seen:
            continue
        seen.add(key)
        ordered.append((code, True))
    return ordered


def _classify_hint(text: str) -> str | None:
    cleaned = "".join(str(text or "").split())
    if not cleaned:
        return None
    if _COOLDOWN_RE.search(cleaned):
        return "cooldown"
    if _USED_RE.search(cleaned):
        return "already_used"
    if _EXPIRED_RE.search(cleaned):
        return "expired"
    return None

