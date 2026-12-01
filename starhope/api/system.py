"""Version, statistics and source-name routes extracted from ``main.py``."""

from __future__ import annotations

import datetime
import re

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from starhope.ai.ai_http import robust_request_get
from starhope.database import Question
from starhope.paths import PROJECT_ROOT


def parse_version_tuple(v_str: str):
    """Parse version string like 'v2.0.1' or '2.0.1' into integer tuple for comparison."""
    if not v_str:
        return (0, 0, 0)
    cleaned = v_str.strip().lstrip("vV").split("-")[0].split("+")[0]
    parts = []
    for p in cleaned.split("."):
        try:
            parts.append(int(re.sub(r"\D", "", p) or "0"))
        except Exception:
            parts.append(0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:3])


def create_system_router(get_db, *, get_server_instance_id):
    router = APIRouter()

    @router.get("/api/version")
    def get_version_info():
        """Return local version info."""
        from starhope import __version__, GITHUB_REPO
        from starhope.paths import project_instance_id
        return {
            "current_version": __version__,
            "repo": GITHUB_REPO,
            "is_git_repo": (PROJECT_ROOT / ".git").exists(),
            "server_instance_id": get_server_instance_id(),
            "project_instance_id": project_instance_id(),
        }

    @router.get("/api/version/check-update")
    def check_version_update():
        """Check for latest release on GitHub."""
        from starhope import __version__, GITHUB_REPO

        current_ver = __version__
        result = {
            "status": "success",
            "current_version": current_ver,
            "latest_version": current_ver,
            "has_update": False,
            "release_title": "",
            "release_body": "",
            "release_url": f"https://github.com/{GITHUB_REPO}/releases/latest",
            "published_at": "",
            "assets": {},
            "is_git_repo": (PROJECT_ROOT / ".git").exists(),
        }

        try:
            url = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
            headers = {
                "Accept": "application/vnd.github.v3+json",
                "User-Agent": "StarHope-Question-Bank-App"
            }
            resp = robust_request_get(url, headers=headers, timeout=5)
            if resp.status_code == 200:
                data = resp.json()
                latest_tag = data.get("tag_name", "").strip()
                latest_ver = latest_tag.lstrip("vV")
                has_update = parse_version_tuple(latest_ver) > parse_version_tuple(current_ver)

                assets_map = {}
                for asset in data.get("assets", []):
                    name = asset.get("name", "")
                    download_url = asset.get("browser_download_url", "")
                    size_mb = round(asset.get("size", 0) / (1024 * 1024), 1)
                    download_count = asset.get("download_count", 0)
                    if "macOS" in name or "mac" in name.lower() or "darwin" in name.lower():
                        assets_map["macOS"] = {"name": name, "url": download_url, "size_mb": size_mb, "downloads": download_count}
                    elif "Windows" in name or "win" in name.lower():
                        assets_map["Windows"] = {"name": name, "url": download_url, "size_mb": size_mb, "downloads": download_count}

                result.update({
                    "latest_version": latest_tag,
                    "has_update": has_update,
                    "release_title": data.get("name", "") or latest_tag,
                    "release_body": data.get("body", ""),
                    "release_url": data.get("html_url", result["release_url"]),
                    "published_at": data.get("published_at", ""),
                    "assets": assets_map
                })
            else:
                result["status"] = "warning"
                result["message"] = f"GitHub API 返回状态码: {resp.status_code}"
        except Exception as e:
            result["status"] = "warning"
            result["message"] = f"检查更新超时或失败: {str(e)}"

        return result

    @router.get("/api/stats")
    def get_db_stats(db=Depends(get_db)):
        try:
            total = db.query(Question).count()
            normal = db.query(Question).filter(Question.difficulty == "normal").count()
            easy_error = db.query(Question).filter(Question.difficulty == "easy_error").count()
            challenge = db.query(Question).filter(Question.difficulty == "challenge").count()
            qiangji = db.query(Question).filter(Question.difficulty == "qiangji").count()

            rows = db.query(Question.category_compulsory, Question.category_chapter).all()
            comp_chap_stats = {}
            for comp, chap in rows:
                comp_val = comp or "未分类"
                chap_val = chap or "未分章节"
                comp_chap_stats.setdefault(comp_val, {})
                comp_chap_stats[comp_val][chap_val] = comp_chap_stats[comp_val].get(chap_val, 0) + 1

            def compulsory_sort_key(comp_name: str):
                if not comp_name or comp_name == "未分类":
                    return (99, 99, comp_name or "")
                num_map = {'一': 1, '二': 2, '三': 3, '四': 4, '五': 5, '六': 6, '1': 1, '2': 2, '3': 3, '4': 4, '5': 5, '6': 6}
                is_comp = 0 if ("必修" in comp_name and "选" not in comp_name) else 1
                num = 99
                for k, v in num_map.items():
                    if k in comp_name:
                        num = min(num, v)
                return (is_comp, num, comp_name)

            sorted_comp_chap_stats = {
                k: comp_chap_stats[k]
                for k in sorted(comp_chap_stats.keys(), key=compulsory_sort_key)
            }

            daily_adds = {}
            for (created_at,) in db.query(Question.created_at).all():
                if created_at:
                    local_time = created_at + datetime.timedelta(hours=8)
                    date_str = local_time.strftime("%Y-%m-%d")
                    daily_adds[date_str] = daily_adds.get(date_str, 0) + 1

            return {
                "status": "success",
                "total_count": total,
                "normal_count": normal,
                "easy_error_count": easy_error,
                "challenge_count": challenge,
                "qiangji_count": qiangji,
                "compulsory_chapter_counts": sorted_comp_chap_stats,
                "daily_adds": daily_adds
            }
        except Exception as e:
            return JSONResponse(
                content={"status": "error", "message": f"获取统计数据失败: {str(e)}"},
                status_code=500
            )

    @router.get("/api/sources")
    def get_sources(db=Depends(get_db)):
        sources = []
        for (value,) in db.query(Question.source).distinct().all():
            if value and value.strip():
                sources.append(value.strip())
        sources.sort(key=str.lower)
        return sources

    return router
