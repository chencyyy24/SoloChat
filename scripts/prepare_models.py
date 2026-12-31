"""将固定版本的公开模型准备到本机静态资源目录，浏览器只向同源请求。"""
import hashlib
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / "models"
BASE = "https://firefox-settings-attachments.cdn.mozilla.net/"
manifest = json.loads((ROOT / "src/translation/manifest.json").read_text())


def valid(path, item):
    if not path.is_file() or path.stat().st_size != item["size"]:
        return False
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest() == item["hash"]


def prepare(item):
    path = DEST / item["hash"]
    if valid(path, item):
        return
    temp = path.with_suffix(".part")
    subprocess.run(["curl.exe", "-fsSL", "--proto", "=https", "--max-time", "180",
                    "--retry", "3", "-o", str(temp), BASE + item["location"]], check=True)
    if not valid(temp, item):
        raise RuntimeError("资源校验失败 " + item["hash"])
    temp.replace(path)
    print("OK", item["hash"][:12], item["size"], flush=True)


if __name__ == "__main__":
    DEST.mkdir(exist_ok=True)
    resources = {f["hash"]: f for pair in manifest.values() for f in pair["files"].values()}
    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(prepare, resources.values()))
