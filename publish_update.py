"""Publish Social Media Studio PC & Android updates to GitHub Releases (24/7 Cloud OTA).

Usage:
    python publish_update.py --notes "Mo ta ban cap nhat"
    python publish_update.py --ui-only --notes "Cap nhat giao dien"
"""

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import requests

REPO_OWNER = "tatkhang15"
REPO_NAME = "social-media-studio"
RELEASE_TAG = "latest"
BASE_DIR = Path(__file__).resolve().parent


def get_github_token() -> str:
    proc = subprocess.run(
        ["git", "credential", "fill"],
        input="protocol=https\nhost=github.com\n\n",
        capture_output=True,
        text=True,
        check=True,
    )
    for line in proc.stdout.splitlines():
        if line.startswith("password="):
            return line.split("=", 1)[1].strip()
    raise RuntimeError("Khong tim thay GitHub token trong Git Credential Manager.")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def format_bytes(n: int) -> str:
    v = float(n)
    for u in ("B", "KB", "MB", "GB"):
        if v < 1024.0 or u == "GB":
            return f"{v:.1f} {u}" if u != "B" else f"{int(v)} B"
        v /= 1024.0
    return f"{n} B"


def ensure_repo_and_release(headers: dict[str, str], version: str, notes: str) -> dict:
    api_repo = f"https://api.github.com/repos/{REPO_OWNER}/{REPO_NAME}"
    r = requests.get(api_repo, headers=headers, timeout=20)
    if r.status_code == 404:
        print(f"Creating public repository {REPO_OWNER}/{REPO_NAME}...")
        cr = requests.post(
            "https://api.github.com/user/repos",
            headers=headers,
            json={
                "name": REPO_NAME,
                "description": "Social Media Studio - Automated 24/7 Cloud Update Releases (PC & Android)",
                "private": False,
                "auto_init": True,
            },
            timeout=20,
        )
        cr.raise_for_status()
    else:
        r.raise_for_status()

    rel_url = f"{api_repo}/releases/tags/{RELEASE_TAG}"
    rr = requests.get(rel_url, headers=headers, timeout=20)
    body_md = f"### Social Media Studio — Bản cập nhật `{version}`\n\n{notes}\n"
    if rr.status_code == 404:
        print(f"Creating release '{RELEASE_TAG}'...")
        cr = requests.post(
            f"{api_repo}/releases",
            headers=headers,
            json={
                "tag_name": RELEASE_TAG,
                "name": f"Latest ({version})",
                "body": body_md,
                "draft": False,
                "prerelease": False,
            },
            timeout=20,
        )
        cr.raise_for_status()
        return cr.json()
    rr.raise_for_status()
    rel = rr.json()
    ur = requests.patch(
        f"{api_repo}/releases/{rel['id']}",
        headers=headers,
        json={"name": f"Latest ({version})", "body": body_md},
        timeout=20,
    )
    ur.raise_for_status()
    return ur.json()


def upload_asset(
    headers: dict[str, str],
    release: dict,
    asset_name: str,
    file_path: Path,
    content_type: str = "application/octet-stream",
) -> None:
    # Delete existing asset with same name first
    for existing in release.get("assets") or []:
        if existing.get("name") == asset_name:
            del_url = f"https://api.github.com/repos/{REPO_OWNER}/{REPO_NAME}/releases/assets/{existing['id']}"
            dr = requests.delete(del_url, headers=headers, timeout=20)
            dr.raise_for_status()

    upload_base = release["upload_url"].split("{", 1)[0]
    up_headers = {**headers, "Content-Type": content_type}
    size_mb = file_path.stat().st_size / (1024 * 1024)
    print(f"Uploading {asset_name} ({size_mb:.2f} MB)...")
    with file_path.open("rb") as fh:
        ur = requests.post(
            upload_base,
            params={"name": asset_name},
            headers=up_headers,
            data=fh,
            timeout=(20, 300),
        )
    ur.raise_for_status()
    print(f"  OK -> {ur.json().get('browser_download_url')}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--notes", default="Cập nhật tính năng & sửa lỗi mới nhất.")
    parser.add_argument("--skip-apk", action="store_true", help="Skip uploading APK (UI/PC update only)")
    parser.add_argument("--skip-exe", action="store_true", help="Skip uploading EXE")
    args = parser.parse_args()

    token = get_github_token()
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }

    apk_path = BASE_DIR / "SocialMediaStudio.apk"
    exe_path = BASE_DIR / "SocialMediaStudio.exe"
    android_ui = BASE_DIR / "android_app" / "app" / "src" / "main" / "assets" / "index.html"
    pc_app = BASE_DIR / "app.py"
    pc_ui = BASE_DIR / "static" / "index.html"

    version = datetime.now().strftime("%Y.%m.%d.%H%M")
    dl_base = f"https://github.com/{REPO_OWNER}/{REPO_NAME}/releases/download/{RELEASE_TAG}"

    manifest = {
        "version": version,
        "notes": args.notes,
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "android": {
            "apk_available": apk_path.exists(),
            "apk_sha256": sha256_file(apk_path) if apk_path.exists() else "",
            "apk_size": apk_path.stat().st_size if apk_path.exists() else 0,
            "apk_size_label": format_bytes(apk_path.stat().st_size) if apk_path.exists() else "",
            "apk_url": f"{dl_base}/SocialMediaStudio.apk",
            "ui_available": android_ui.exists(),
            "ui_sha256": sha256_file(android_ui) if android_ui.exists() else "",
            "ui_url": f"{dl_base}/android_index.html",
        },
        "pc": {
            "app_py_sha256": sha256_file(pc_app),
            "app_py_url": f"{dl_base}/app.py",
            "ui_sha256": sha256_file(pc_ui),
            "ui_url": f"{dl_base}/pc_index.html",
            "exe_available": exe_path.exists(),
            "exe_sha256": sha256_file(exe_path) if exe_path.exists() else "",
            "exe_size": exe_path.stat().st_size if exe_path.exists() else 0,
            "exe_size_label": format_bytes(exe_path.stat().st_size) if exe_path.exists() else "",
            "exe_url": f"{dl_base}/SocialMediaStudio.exe",
        },
    }

    release = ensure_repo_and_release(headers, version, args.notes)

    upload_asset(headers, release, "app.py", pc_app, "text/x-python")
    upload_asset(headers, release, "pc_index.html", pc_ui, "text/html")
    if android_ui.exists():
        upload_asset(headers, release, "android_index.html", android_ui, "text/html")
    if not args.skip_apk and apk_path.exists():
        upload_asset(headers, release, "SocialMediaStudio.apk", apk_path, "application/vnd.android.package-archive")
    if not args.skip_exe and exe_path.exists():
        upload_asset(headers, release, "SocialMediaStudio.exe", exe_path, "application/vnd.microsoft.portable-executable")

    manifest_tmp = BASE_DIR / "data" / "_manifest_upload.json"
    manifest_tmp.parent.mkdir(parents=True, exist_ok=True)
    manifest_tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        # Refresh release asset list before uploading manifest.json
        rel_refresh = requests.get(
            f"https://api.github.com/repos/{REPO_OWNER}/{REPO_NAME}/releases/{release['id']}",
            headers=headers,
            timeout=20,
        ).json()
        upload_asset(headers, rel_refresh, "manifest.json", manifest_tmp, "application/json")
    finally:
        manifest_tmp.unlink(missing_ok=True)

    print(f"\nPUBLISHED_OK version={version} manifest={dl_base}/manifest.json")


if __name__ == "__main__":
    main()
