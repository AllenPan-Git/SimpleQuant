"""
发布新版本（默认全云端测试与三平台打包，本机一步到底）

    .venv\\Scripts\\python tools\\release.py keygen        第一次：生成更新签名密钥，并把公钥写进 simplequant/update/__init__.py
    .venv\\Scripts\\python tools\\release.py               一步到底：建草稿 → 推标签 → 等 Actions 三平台测试与打包 → 本机签名 → 公开（自动触发云端同步 R2）
    .venv\\Scripts\\python tools\\release.py --yes         同上，跳过确认提示
    .venv\\Scripts\\python tools\\release.py --draft       建草稿、推标签并签完三平台清单后停在草稿，不自动公开
    .venv\\Scripts\\python tools\\release.py --sign-only   上次等待中断时接着签名（默认签完直接公开；加 --draft 则停在草稿）
    .venv\\Scripts\\python tools\\release.py publish       公开草稿：按 CHANGELOG.md 更新说明，等 Actions 全部通过后公开
    .venv\\Scripts\\python tools\\release.py --local-build 兜底：在本机打包 Windows 并上传，仅 macOS / Linux 走 Actions
    .venv\\Scripts\\python tools\\release.py --no-upload   只在本机打包 Windows 并生成 dist\\release\\<版本>\\，不打标签、不上传
    .venv\\Scripts\\python tools\\release.py sync-r2       手动把已发布的 GitHub Release 同步到 Cloudflare R2（默认最新正式版，或 --version 指定）
    python tools/release.py build-win                    GitHub Actions 里调用：打包 Windows exe 与 Setup.exe
    python tools/release.py ci --upload                  GitHub Actions 里调用：生成本平台清单（未签名）与补丁包并上传到草稿

三个系统（PyInstaller 不能交叉编译，全在 GitHub Actions 各自系统上并行测试与打包）：
    - 推送 v* 标签后，.github/workflows/build.yml 在 Windows / macOS / Linux 上并行跑全量测试、打包、冒烟测试，
      由 `release.py ci --upload` 上传安装包、补丁包、未签名的 manifest*.json 到草稿；
    - 本机的 release.py 只下载 3 个清单文件（共约 1 MB），用本机私钥签名并上传 .sig（私钥始终不出本机）；
    - 等 Actions 全部通过后自动公开 Release，随即触发 .github/workflows/sync-r2.yml 在云端同步到 Cloudflare R2。
    - 全程无需在本机跑全量测试或打包，本机流量 < 2 MB。

发布前：改好 simplequant/__init__.py 的版本号，在 CHANGELOG.md 把「未发布」改成「<版本>（日期）」，
        提交并推送到 GitHub。发布说明的「更新内容」「Changes」两节取自 CHANGELOG.md。

密钥与令牌放在 %USERPROFILE%\\.simplequant-release\\（不在项目里，不会被提交）：
    signing_key        Ed25519 私钥（十六进制）。务必备份：丢失后已安装的程序无法再验证新版本，只能手动重装
    github_token.txt   GitHub fine-grained 令牌（只授权 SimpleQuant 仓库的 Contents 读写）；
                       也可以用环境变量 SIMPLEQUANT_GITHUB_TOKEN
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from simplequant import __version__  # noqa: E402
from simplequant import update as cfg  # noqa: E402
from simplequant.update import ed25519, manifest as mf  # noqa: E402
from simplequant import system  # noqa: E402

KEY_DIR = Path.home() / ".simplequant-release"
KEY_FILE = KEY_DIR / "signing_key"
TOKEN_FILE = KEY_DIR / "github_token.txt"
DIST = ROOT / "dist"
APP = DIST / "windows" / "SimpleQuant"
OUT_ROOT = DIST / "release"
API = f"https://api.github.com/repos/{os.environ.get('GITHUB_REPOSITORY') or cfg.REPO}"
MAX_PATCHES = 5
UNIX_TARGETS = ["macos-arm64", "linux-x86_64"]     # 与 .github/workflows/build.yml 的矩阵一致（Intel Mac 最后支持 0.2.5）
ALL_TARGETS = ["windows", *UNIX_TARGETS]           # 全云端打包时的三平台清单
LAST_INTEL = "0.2.5"     # Intel Mac（macos-x86_64）最后支持的版本，发布说明里注明
CI_WAIT_MIN = 45
MIRROR_URL = "https://1829763294.share.123pan.cn/123pan/mv2ejv-wbhtA?pwd=ZfDO"     # 123 云盘（提取码 ZfDO），备用镜像
SITE_DOWNLOAD_URL = "https://simplequant.org/#download"
R2_BUCKET = "simplequant-releases"
R2_PUBLIC_BASE = cfg.R2_BASE
R2_KEEP_VERSIONS = 2       # R2 仅保留最近 N 个正式版本的资产（当前最新版 + 1 个旧版缓冲），控制免费存储占用
R2_SKIP_SUBSTRINGS = ("linux-x86_64",)   # Linux 装机极少且包体较大，保留走 GitHub Releases
WRANGLER_MAX_BYTES = 300 * 1024 * 1024   # wrangler r2 object put 单文件上限 300 MiB
WRANGLER_DIR = Path(os.environ.get("SIMPLEQUANT_WRANGLER_DIR") or (ROOT.parent / "SimpleQuant-site" / "worker"))
# 固定的打包环境：两次打包同样的代码得到相同的文件（见文件开头）
BUILD_ENV = {"PYTHONHASHSEED": "0", "SOURCE_DATE_EPOCH": "1735689600"}


def die(msg: str):
    print(f"\n[停止] {msg}")
    sys.exit(1)


def run(cmd: list, **kw) -> str:
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", **kw)
    if r.returncode:
        die(f"命令失败：{' '.join(map(str, cmd))}\n{r.stdout[-3000:]}\n{r.stderr[-3000:]}")
    return r.stdout.strip()


def git(*args) -> str:
    return run(["git", *args])


# ---------- 密钥 ----------
def keygen(force: bool):
    if KEY_FILE.exists() and not force:
        die(f"已有签名密钥 {KEY_FILE}。重新生成会让已安装的程序无法验证以后的版本；确实需要时加 --force")
    secret = os.urandom(32)
    KEY_DIR.mkdir(parents=True, exist_ok=True)
    KEY_FILE.write_text(secret.hex(), encoding="ascii")
    pub = ed25519.public_key(secret).hex()
    init = ROOT / "simplequant" / "update" / "__init__.py"
    text = init.read_text(encoding="utf-8")
    text = re.sub(r'^PUBLIC_KEY = "[0-9a-f]*"', f'PUBLIC_KEY = "{pub}"', text, count=1, flags=re.M)
    init.write_text(text, encoding="utf-8")
    print(f"私钥：{KEY_FILE}（请备份到安全的地方，不要发给别人、不要提交到仓库）")
    print(f"公钥：{pub}（已写入 {init.relative_to(ROOT)}）")


def load_secret() -> bytes:
    if not KEY_FILE.exists():
        die(f"没有签名密钥 {KEY_FILE}，先运行 release.py keygen")
    secret = bytes.fromhex(KEY_FILE.read_text(encoding="ascii").strip())
    if ed25519.public_key(secret).hex() != cfg.PUBLIC_KEY:
        die("签名私钥与 simplequant/update/__init__.py 里的 PUBLIC_KEY 不对应")
    return secret


def load_token() -> str:
    token = os.environ.get("SIMPLEQUANT_GITHUB_TOKEN") or (
        TOKEN_FILE.read_text(encoding="utf-8").strip() if TOKEN_FILE.exists() else "")
    if not token:
        die(f"没有 GitHub 令牌：把令牌保存到 {TOKEN_FILE}，或设置环境变量 SIMPLEQUANT_GITHUB_TOKEN")
    return token


# ---------- 打包 ----------
def find_iscc() -> Path:
    env = os.environ.get
    for base in (Path(env("LOCALAPPDATA", "-")) / "Programs", Path(env("ProgramFiles(x86)", "-")),
                 Path(env("ProgramFiles", "-"))):
        if (p := base / "Inno Setup 6" / "ISCC.exe").exists():
            return p
    die("没有找到 Inno Setup 6（winget install JRSoftware.InnoSetup）")


def build(version: str) -> Path:
    env = {**os.environ, **BUILD_ENV}
    print("打包 exe（约 2 分钟）…")
    run([sys.executable, "-m", "PyInstaller", "SimpleQuant.spec", "--noconfirm", "--clean",
         "--distpath", str(DIST / "windows"), "--workpath", str(ROOT / "build" / "windows")], env=env)
    print("生成安装包…")
    run([str(find_iscc()), "/Q", f"/DAppVersion={version}", str(ROOT / "installer" / "SimpleQuant.iss")])
    installer = DIST / "windows" / f"SimpleQuant-{version}-Setup.exe"
    if not installer.exists():
        die(f"没有找到安装包 {installer}")
    return installer


# ---------- 旧版本清单 ----------
def previous_manifests(version: str, token: str | None, out_root: Path | None = OUT_ROOT,
                       target: str = "windows") -> dict[str, dict]:
    """{旧版本: files}，最多 MAX_PATCHES 个，从新到旧（out_root=None：只从 GitHub 读，GitHub Actions 里用）"""
    found = {}
    name, sig_name = mf.manifest_name(target), mf.signature_name(target)
    for p in (out_root.glob(f"*/{name}") if out_root else []):
        try:
            m = json.loads(p.read_text(encoding="utf-8"))
            found[m["version"]] = m["files"]
        except (OSError, ValueError, KeyError):
            pass
    try:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        rels = requests.get(f"{API}/releases?per_page=30", headers=headers, timeout=30).json()
        for rel in rels:
            v = rel["tag_name"].lstrip("vV")
            if rel.get("draft") or v in found:
                continue
            assets = {a["name"]: a["browser_download_url"] for a in rel.get("assets", [])}
            if name in assets and sig_name in assets:
                data = requests.get(assets[name], timeout=60).content
                sig = requests.get(assets[sig_name], timeout=60).text
                found[v] = mf.load_verified(data, sig, cfg.PUBLIC_KEY)["files"]
    except (requests.RequestException, ValueError, KeyError, TypeError, mf.ManifestError) as e:
        print(f"  （没能从 GitHub 读取旧版本清单：{e}；只用本机已有的）")
    cur = mf.parse_version(version)
    older = sorted((v for v in found if mf.parse_version(v) < cur), key=mf.parse_version, reverse=True)
    return {v: found[v] for v in older[:MAX_PATCHES]}


def asset_info(path: Path, **extra) -> dict:
    return {"name": path.name, "sha256": mf.sha256_file(path), "size": path.stat().st_size, **extra}


def make_patches(version: str, app: Path, files: dict, previous: dict[str, dict], out: Path,
                 target: str = "windows") -> dict:
    """与每个旧版本比较，只打包变化的文件；在 macOS / Linux 上打的 zip 带权限位（可执行文件解压后仍可执行）"""
    patches = {}
    for old_v, old_files in previous.items():
        changed, removed = mf.diff(old_files, files)
        tag = "" if target == "windows" else f"-{target}"
        z = out / f"SimpleQuant-{version}{tag}-from-{old_v}.zip"
        with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
            for r in changed:
                zf.write(app / r, r)
        patches[old_v] = asset_info(z, files=changed, removed=removed)
        print(f"  补丁 {old_v} → {version}：{len(changed)} 个文件，{z.stat().st_size / 1e6:.2f} MB，删除 {len(removed)} 个")
    return patches


def make_release(version: str, installer: Path, token: str | None, app: Path = APP, out_root: Path = OUT_ROOT) -> Path:
    """生成 out_root/<版本>/：安装包、补丁包、manifest.json 与签名、发布说明初稿"""
    secret = load_secret()
    out = out_root / version
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    shutil.copy2(installer, out / installer.name)
    print("计算程序文件校验值…")
    files = mf.hash_tree(app)
    patches = make_patches(version, app, files, previous_manifests(version, token, out_root), out)
    m = {"app": "SimpleQuant", "version": version, "files": files,
         "installer": asset_info(out / installer.name), "patches": patches}
    data = mf.dumps(m)
    (out / mf.MANIFEST).write_bytes(data)
    (out / mf.SIGNATURE).write_text(mf.sign(data, secret), encoding="ascii")
    mf.load_verified(data, (out / mf.SIGNATURE).read_text(encoding="ascii"), cfg.PUBLIC_KEY)   # 自检
    (out / "release_notes.md").write_text(release_notes(version, installer.name), encoding="utf-8")
    print(f"\n发布文件：{out}")
    return out


def changelog(version: str, path: Path = ROOT / "CHANGELOG.md") -> tuple[str, str]:
    """CHANGELOG.md 里该版本的「更新内容」「Changes」两节（版本标题形如「## 0.2.1（2026-10-05）」）"""
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    m = re.search(rf"^## {re.escape(version)}(?![.\d]).*?$(.*?)(?=^## |\Z)", text, re.M | re.S)
    if not m:
        die(f"CHANGELOG.md 里没有 {version} 的条目：把「## 未发布」改成「## {version}（日期）」，提交后再运行")
    parts = {}
    for title in ("更新内容", "Changes"):
        sec = re.search(rf"^### {title}\s*$(.*?)(?=^### |\Z)", m.group(1), re.M | re.S)
        parts[title] = sec.group(1).strip() if sec else ""
        if not parts[title]:
            die(f"CHANGELOG.md 的 {version} 缺少「### {title}」一节")
    return parts["更新内容"], parts["Changes"]


def release_notes(version: str, installer: str) -> str:
    n = f"SimpleQuant-{version}"
    zh, en = changelog(version)
    # 附件列表按文件名排序、无法调整，安装包会排在 manifest 后面；所以下载表放在说明最前面，文件名直接做成链接
    base = f"https://github.com/{os.environ.get('GITHUB_REPOSITORY') or cfg.REPO}/releases/download/v{version}"
    win, arm, lin = installer, f"{n}-macos-arm64.dmg", f"{n}-linux-x86_64.tar.gz"
    a = lambda f: f"[{f}]({base}/{f})"  # noqa: E731
    intel = base.replace("/download/", "/tag/").rsplit("/", 1)[0] + f"/v{LAST_INTEL}"
    return (
        f"## 下载\n首次安装请点击下载（已安装 0.1.1 及以后版本的程序会自动检测并下载更新）：\n\n"
        f"| 系统 | 安装包 |\n|---|---|\n"
        f"| Windows 10 / 11（64 位，无需管理员权限） | {a(win)} |\n"
        f"| macOS 11 及以上（Apple 芯片：M1 / M2 / M3 / M4…） | {a(arm)} |\n"
        f"| Linux（x86_64） | {a(lin)} |\n\n"
        f"Intel 芯片的 Mac 最后支持的版本是 [{LAST_INTEL}]({intel})，已安装的可以继续使用，此后的版本不再提供。\n\n"
        f"官网直连高速下载（Cloudflare 节点，无需登录）：{SITE_DOWNLOAD_URL}\n"
        f"备用国内网盘（123 云盘）：{MIRROR_URL}\n\n"
        f"macOS 版未经 Apple 公证，第一次打开会被拦下：请在「系统设置 → 隐私与安全性」中点「仍要打开」，"
        f"或在终端运行 `xattr -dr com.apple.quarantine /Applications/SimpleQuant.app`。\n\n"
        f"下方「Assets」中的其余文件（manifest、`-from-` 增量包）供程序自动更新使用，无需下载。\n\n"
        f"## 更新内容\n{zh}\n\n"
        f"> 本软件仅供学习与研究使用，不构成任何投资建议。\n\n---\n\n"
        f"## Download\nFor a fresh install: {a(win)} (Windows), {a(arm)} (macOS, Apple silicon) "
        f"or {a(lin)} (Linux). Intel Macs are supported up to [{LAST_INTEL}]({intel}). Installed copies (0.1.1 or later) update themselves. The macOS app is not notarized: "
        f"on first launch, allow it under System Settings → Privacy & Security → Open Anyway. "
        f"The other assets are used by the auto-updater.\n\n"
        f"## Changes\n{en}\n\n"
        f"This software is for learning and research only and is not investment advice.\n")


# ---------- GitHub ----------
def github(token: str) -> requests.Session:
    s = requests.Session()
    s.headers.update({"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                      "X-GitHub-Api-Version": "2022-11-28"})
    # 等 Actions 时要轮询几十分钟，偶尔连接被断开不应让发布中断；只重试 GET 等幂等请求，上传（POST）不重试
    retry = Retry(total=5, connect=5, read=5, backoff_factor=2, status_forcelist=(502, 503, 504),
                  allowed_methods=frozenset({"GET", "HEAD"}))
    s.mount("https://", HTTPAdapter(max_retries=retry))
    return s


def find_release(s: requests.Session, tag: str) -> dict | None:
    """按标签找发布（包括草稿；草稿只有有写权限的令牌才能看到）"""
    r = s.get(f"{API}/releases?per_page=30", timeout=30)
    if r.status_code == 401:
        die("GitHub 令牌无效或已过期")
    r.raise_for_status()
    return next((x for x in r.json() if x["tag_name"] == tag), None)


def upload_asset(s: requests.Session, rel: dict, path: Path, name: str | None = None):
    """上传一个文件；同名的旧文件先删掉（重新运行时）"""
    name = name or path.name
    for a in rel.get("assets", []):
        if a["name"] == name:
            s.delete(f"{API}/releases/assets/{a['id']}", timeout=30).raise_for_status()
    print(f"  上传 {name}（{path.stat().st_size / 1e6:.1f} MB）…")
    with open(path, "rb") as f:
        r = s.post(rel["upload_url"].split("{")[0], params={"name": name}, data=f, timeout=(30, 900),
                   headers={"Content-Type": "application/octet-stream", "Content-Length": str(path.stat().st_size)})
    r.raise_for_status()
    if r.json()["name"] != name:
        die(f"GitHub 把文件名改成了 {r.json()['name']}（文件名只能用英文字母、数字和 .-_）")


def download_asset(s: requests.Session, asset: dict) -> bytes:
    """草稿里的文件没有公开下载地址，要用 API 加令牌下载"""
    r = s.get(f"{API}/releases/assets/{asset['id']}", headers={"Accept": "application/octet-stream"}, timeout=120)
    r.raise_for_status()
    return r.content


# ---------- 上传 ----------
def check_git(version: str):
    if git("status", "--porcelain", "--untracked-files=no"):
        die("有未提交的改动，先提交并推送")
    git("fetch", "origin", "--tags")
    if subprocess.run(["git", "merge-base", "--is-ancestor", "HEAD", "origin/main"], cwd=ROOT).returncode:
        die("当前提交还没有推送到 origin/main，先 git push")
    tag = f"v{version}"
    if git("tag", "--list", tag):
        if git("rev-list", "-n", "1", tag) != git("rev-parse", "HEAD"):
            die(f"标签 {tag} 已存在且不是当前提交；版本号是否忘了改？")


def create_draft_and_tag(version: str, token: str) -> dict:
    """建草稿并推标签（不上传大文件；触发 GitHub Actions 三平台并行测试与打包）"""
    s = github(token)
    tag = f"v{version}"
    rel = find_release(s, tag)
    if rel and not rel["draft"]:
        die(f"{tag} 已经发布过；要发新版本请先改版本号")
    body = release_notes(version, f"SimpleQuant-{version}-Setup.exe")
    if not rel:
        r = s.post(f"{API}/releases", json={"tag_name": tag, "name": f"SimpleQuant {version}", "body": body,
                                            "draft": True}, timeout=30)
        r.raise_for_status()
        rel = r.json()
    if not git("tag", "--list", tag):
        git("tag", "-a", tag, "-m", f"SimpleQuant {version}")
    git("push", "origin", tag)
    print(f"\n已创建草稿并推送标签 {tag}：{rel['html_url']}")
    return rel


def upload(version: str, out: Path, token: str) -> dict:
    """兜底模式（--local-build）：建草稿、推标签并上传本机打包的 Windows 资产"""
    s = github(token)
    tag = f"v{version}"
    rel = create_draft_and_tag(version, token)

    m = json.loads((out / mf.MANIFEST).read_text(encoding="utf-8"))
    names = [m["installer"]["name"], *(p["name"] for p in m["patches"].values()), mf.MANIFEST, mf.SIGNATURE]
    for name in names:   # 清单和签名最后上传
        upload_asset(s, rel, out / name)
    print(f"\n已上传 Windows 版：{rel['html_url']}")
    return rel


# ---------- 等 GitHub Actions 上传清单后本机签名 ----------
def check_manifest(m: dict, version: str, target: str, assets: dict):
    """签名前检查 GitHub Actions 生成的清单：版本、格式、引用的文件都在草稿里且大小一致"""
    if m.get("app") != "SimpleQuant" or mf.parse_version(m.get("version", "")) != mf.parse_version(version):
        die(f"{mf.manifest_name(target)} 的版本是 {m.get('version')}，不是 {version}")
    if not all(mf.safe_path(r) for r in m["files"]) or \
            not all(mf.safe_link(r, t) for r, t in m.get("links", {}).items()):
        die(f"{mf.manifest_name(target)} 里有不安全的路径")
    primary_key = "installer" if target == "windows" else "archive"
    if primary_key not in m:
        die(f"{mf.manifest_name(target)} 缺少 {primary_key} 字段")
    for a in [m[primary_key], *m.get("patches", {}).values()]:
        if a["name"] not in assets or assets[a["name"]]["size"] != a["size"]:
            die(f"草稿里没有 {a['name']}，或大小与清单不一致")


check_unix_manifest = check_manifest   # 兼容旧调用与单元测试


def sign_targets(version: str, token: str, targets: list[str] = ALL_TARGETS,
                 out_root: Path = OUT_ROOT, wait_min: float = CI_WAIT_MIN):
    secret = load_secret()
    s = github(token)
    tag = f"v{version}"
    out = out_root / version
    out.mkdir(parents=True, exist_ok=True)
    pending = list(targets)
    deadline = time.time() + wait_min * 60
    print(f"\n等待 GitHub Actions 打包 {', '.join(pending)}（通常 15~20 分钟，最多等 {wait_min} 分钟）…")
    while pending:
        rel = find_release(s, tag)
        if not rel:
            die(f"没有找到 {tag} 的发布草稿")
        assets = {a["name"]: a for a in rel["assets"]}
        for target in list(pending):
            name, sig_name = mf.manifest_name(target), mf.signature_name(target)
            if name not in assets:
                continue
            data = download_asset(s, assets[name])
            check_manifest(json.loads(data.decode("utf-8")), version, target, assets)
            (out / name).write_bytes(data)
            (out / sig_name).write_text(mf.sign(data, secret), encoding="ascii")
            mf.load_verified(data, (out / sig_name).read_text(encoding="ascii"), cfg.PUBLIC_KEY)   # 自检
            upload_asset(s, rel, out / sig_name)
            pending.remove(target)
            print(f"  {target}：已签名")
        if pending:
            if time.time() > deadline:
                die(f"还没等到 {', '.join(pending)}；在 GitHub 的 Actions 页面查看打包进度，完成后运行 "
                    f"release.py --sign-only。未签名的平台不会收到自动更新")
            time.sleep(30)
    print(f"\n全部平台已签名就绪：{rel['html_url']}")


def sign_unix(version: str, token: str, out_root: Path = OUT_ROOT, wait_min: float = CI_WAIT_MIN):
    sign_targets(version, token, UNIX_TARGETS, out_root=out_root, wait_min=wait_min)


# ---------- 发布草稿 ----------
def publish(version: str, token: str, wait_min: float = CI_WAIT_MIN, local_r2: bool = False,
            skip_ci_wait: bool = False):
    """按 CHANGELOG.md 重新生成说明；等该标签的 GitHub Actions 全部结束且通过、各平台清单都已签名，再公开"""
    s = github(token)
    tag = f"v{version}"
    rel = find_release(s, tag)
    if not rel:
        die(f"没有找到 {tag} 的发布草稿")
    if not rel["draft"]:
        die(f"{tag} 已经发布过")
    names = {a["name"] for a in rel["assets"]}
    missing = [n for n in [*(mf.manifest_name(t) for t in ALL_TARGETS), *(mf.signature_name(t) for t in ALL_TARGETS)]
               if n not in names]
    if missing:
        die(f"草稿里还缺 {', '.join(missing)}；先运行 release.py --sign-only")
    body = release_notes(version, f"SimpleQuant-{version}-Setup.exe")
    if not skip_ci_wait:
        sha = git("rev-list", "-n", "1", tag)
        deadline = time.time() + wait_min * 60
        print(f"等待 {tag} 的 GitHub Actions 全部结束（三平台测试与打包约 15~20 分钟）…")
        while True:
            # 公开仓库查询运行状态不需要令牌（fine-grained 令牌未必有 Actions 权限）
            runs = requests.get(f"{API}/actions/runs", params={"head_sha": sha, "event": "push"},
                                timeout=30).json().get("workflow_runs", [])
            runs = [r for r in runs if r["head_branch"] == tag]     # 同一提交先前推到 ci/** 分支的运行不算
            if runs and all(r["status"] == "completed" for r in runs):
                bad = [f"{r['name']}：{r['conclusion']}" for r in runs if r["conclusion"] != "success"]
                if bad:
                    die(f"GitHub Actions 没有全部通过（{'；'.join(bad)}），不发布。确认无碍后可在网页上发布")
                break
            if time.time() > deadline:
                die(f"等了 {wait_min} 分钟 GitHub Actions 还没结束；结束后再运行 release.py publish")
            time.sleep(30)
    else:
        print(f"已跳过等待 {tag} 的 GitHub Actions 测试完成，直接公开已签名的三平台发布包…")
    # 修改发布草稿时必须同时传 tag_name，否则 GitHub 会把草稿的标签重置成 untagged-…
    r = s.patch(f"{API}/releases/{rel['id']}", json={"tag_name": tag, "body": body, "draft": False}, timeout=30)
    r.raise_for_status()
    pub = r.json()
    print(f"\n已正式发布：{pub['html_url']}")
    if local_r2:
        try:
            sync_r2(version, token)
        except BaseException as e:  # noqa: BLE001 - GitHub 已发布，R2 同步失败只提示重试
            print(f"\n[警告] 本机 R2 同步未完成（{e}）；GitHub Release 已公开，可稍后单独运行：\n"
                  f"  .venv\\Scripts\\python tools\\release.py sync-r2 --version {version}")
    else:
        print("已自动触发 GitHub Actions（Sync Release to R2）在云端同步到 Cloudflare R2，本机无需再上传。")


# ---------- Cloudflare R2 公开分发同步 ----------
def _content_type(name: str) -> str:
    low = name.lower()
    if low.endswith(".json"):
        return "application/json; charset=utf-8"
    if low.endswith(".sig") or low.endswith(".txt") or low.endswith(".md"):
        return "text/plain; charset=utf-8"
    if low.endswith(".zip"):
        return "application/zip"
    if low.endswith(".tar.gz") or low.endswith(".tgz"):
        return "application/gzip"
    return "application/octet-stream"


def build_r2_latest(rel: dict, base_url: str = R2_PUBLIC_BASE, r2_names: set[str] | None = None) -> dict:
    """将 GitHub Release JSON 转为 R2 公开桶的 latest.json（与 GitHub /releases/latest 字段兼容）。
    r2_names 不为 None 时，仅把已传到 R2 的资产改写为 dl.simplequant.org，其余（如 >300 MiB 的大包）保留原 GitHub 地址"""
    tag = rel["tag_name"]
    base = base_url.rstrip("/")
    return {
        "tag_name": tag,
        "name": rel.get("name") or f"SimpleQuant {tag.lstrip('vV')}",
        "body": rel.get("body") or "",
        "html_url": rel.get("html_url") or f"{cfg.RELEASES_PAGE}/tag/{tag}",
        "assets": [
            {
                "name": a["name"],
                "size": a["size"],
                "browser_download_url": (
                    f"{base}/{tag}/{a['name']}"
                    if (r2_names is None or a["name"] in r2_names)
                    else a["browser_download_url"]
                ),
            }
            for a in rel.get("assets", [])
        ],
    }


def _wrangler_cmd(*args: str) -> list[str]:
    if shutil.which("wrangler"):
        return ["wrangler", *args]
    npx = "npx.cmd" if os.name == "nt" else "npx"
    return [npx, "wrangler", *args]


def _wrangler_cwd() -> Path:
    return WRANGLER_DIR if WRANGLER_DIR.is_dir() else ROOT


def _r2_put(key: str, path: Path, cache_control: str, content_type: str):
    cmd = _wrangler_cmd(
        "r2", "object", "put", f"{R2_BUCKET}/{key}",
        "--file", str(path),
        "--content-type", content_type,
        "--cache-control", cache_control,
        "--remote",
    )
    r = subprocess.run(cmd, cwd=_wrangler_cwd(), capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        die(f"R2 上传失败（{key}）：\n{r.stdout[-2000:]}\n{r.stderr[-2000:]}")


def _r2_delete(key: str):
    cmd = _wrangler_cmd("r2", "object", "delete", f"{R2_BUCKET}/{key}", "--remote")
    r = subprocess.run(cmd, cwd=_wrangler_cwd(), capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        print(f"  （清理旧文件 {key} 失败，忽略：{r.stderr.strip()[-200:]}）")


def _r2_has_object(base_url: str, key: str, expected_size: int) -> bool:
    try:
        r = requests.head(f"{base_url.rstrip('/')}/{key}", timeout=15, allow_redirects=True)
        return r.status_code == 200 and int(r.headers.get("content-length") or -1) == expected_size
    except (requests.RequestException, ValueError):
        return False


def _download_stream(s: requests.Session, url: str, dest: Path, expected_size: int):
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    with s.get(url, stream=True, timeout=(30, 900)) as r:
        r.raise_for_status()
        with open(part, "wb") as f:
            for chunk in r.iter_content(1024 * 1024):
                if chunk:
                    f.write(chunk)
    if part.stat().st_size != expected_size:
        part.unlink(missing_ok=True)
        die(f"下载 {dest.name} 大小不符（期望 {expected_size}）")
    part.replace(dest)


def sync_r2(version: str | None = None, token: str | None = None, keep: int = R2_KEEP_VERSIONS):
    """将已发布的 GitHub Release 资产同步到 Cloudflare R2，并更新 latest.json / 清理过旧版本"""
    s = github(token) if token else requests.Session()
    url = f"{API}/releases/tags/v{version}" if version else f"{API}/releases/latest"
    r = s.get(url, timeout=30)
    if r.status_code == 404:
        die(f"GitHub 上没有找到已发布的版本：{url}")
    r.raise_for_status()
    rel = r.json()
    if rel.get("draft"):
        die(f"{rel['tag_name']} 仍是草稿，不公开同步到 R2")

    tag = rel["tag_name"]
    ver = tag.lstrip("vV")
    assets = rel.get("assets", [])
    if not assets:
        die(f"{tag} 没有任何附件")

    local_dir = OUT_ROOT / ver
    stage_dir = local_dir / ".r2_stage"
    print(f"\n同步 {tag}（共 {len(assets)} 个文件）到 Cloudflare R2（{R2_BUCKET}）…", flush=True)

    uploaded_names: set[str] = set()
    for i, a in enumerate(assets, 1):
        name, size = a["name"], int(a["size"])
        key = f"{tag}/{name}"
        if any(s in name for s in R2_SKIP_SUBSTRINGS):
            print(f"  [{i}/{len(assets)}] 跳过（保留 GitHub 地址）：{name}", flush=True)
            continue
        if size > WRANGLER_MAX_BYTES:
            print(f"  [{i}/{len(assets)}] 跳过超大文件（>{WRANGLER_MAX_BYTES // (1024 * 1024)} MiB，latest.json 保留 GitHub 地址）："
                  f"{name}（{size / (1024 * 1024):.1f} MiB）", flush=True)
            continue
        if _r2_has_object(R2_PUBLIC_BASE, key, size):
            print(f"  [{i}/{len(assets)}] 跳过已存在：{name}（{size / 1e6:.2f} MB）", flush=True)
            uploaded_names.add(name)
            continue
        local_candidates = [local_dir / name, *(local_dir / t / name for t in UNIX_TARGETS)]
        src = next((p for p in local_candidates if p.is_file() and p.stat().st_size == size), None)
        if src is None:
            src = stage_dir / name
            if not (src.is_file() and src.stat().st_size == size):
                print(f"  [{i}/{len(assets)}] 从 GitHub 拉取 {name}（{size / 1e6:.2f} MB）…", flush=True)
                _download_stream(s, a["browser_download_url"], src, size)
        print(f"  [{i}/{len(assets)}] 上传 R2：{key}（{size / 1e6:.2f} MB）…", flush=True)
        _r2_put(key, src, "public, max-age=31536000, immutable", _content_type(name))
        uploaded_names.add(name)

    # 生成并上传 latest.json
    stage_dir.mkdir(parents=True, exist_ok=True)
    latest_path = stage_dir / "latest.json"
    latest_path.write_text(json.dumps(build_r2_latest(rel, r2_names=uploaded_names), ensure_ascii=False, indent=2),
                           encoding="utf-8")
    print("  上传 latest.json …", flush=True)
    _r2_put("latest.json", latest_path, "public, max-age=60", "application/json; charset=utf-8")

    # 读取并更新 versions.json，清理超出 keep 数量的旧版本资产
    index = {"versions": {}}
    try:
        vr = requests.get(f"{R2_PUBLIC_BASE.rstrip('/')}/versions.json", timeout=15)
        if vr.status_code == 200:
            data = vr.json()
            if isinstance(data, dict) and isinstance(data.get("versions"), dict):
                index = data
    except (requests.RequestException, ValueError):
        pass
    index["versions"][ver] = {"tag": tag, "assets": sorted(uploaded_names)}
    ordered = sorted(index["versions"].keys(), key=mf.parse_version, reverse=True)
    for old_v in ordered[keep:]:
        old_info = index["versions"].pop(old_v, {})
        old_tag = old_info.get("tag") or f"v{old_v}"
        print(f"  清理旧版本 {old_tag}（仅保留最近 {keep} 个版本）…", flush=True)
        for old_name in old_info.get("assets", []):
            _r2_delete(f"{old_tag}/{old_name}")
    versions_path = stage_dir / "versions.json"
    versions_path.write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
    _r2_put("versions.json", versions_path, "public, max-age=60", "application/json; charset=utf-8")

    shutil.rmtree(stage_dir, ignore_errors=True)
    print(f"R2 同步完成：{R2_PUBLIC_BASE}/latest.json", flush=True)


# ---------- GitHub Actions 里：本平台的清单与补丁 ----------
def ci(upload_to_release: bool):
    """
    在 Windows / macOS / Linux 打包机上运行（先运行 build-win 或 tools/build_unix.sh）。
    生成未签名的 manifest*.json 与增量补丁包；由标签触发时上传到该标签的发布草稿（GITHUB_TOKEN），
    草稿由本机的 release.py 先建好。
    """
    version, target = __version__, system.TARGET
    dist = DIST / system.SYSTEM
    out = OUT_ROOT / version / target
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    token = os.environ.get("GITHUB_TOKEN")

    if system.WINDOWS:
        app = dist / "SimpleQuant"
        installer = dist / f"SimpleQuant-{version}-Setup.exe"
        if not app.is_dir() or not installer.exists():
            die(f"没有找到 {app} 或 {installer}，先运行 python tools/release.py build-win")
        files = mf.hash_tree(app)
        patches = make_patches(version, app, files, previous_manifests(version, token, None, target), out, target)
        m = {"app": "SimpleQuant", "version": version, "files": files,
             "installer": asset_info(installer), "patches": patches}
        (out / mf.manifest_name(target)).write_bytes(mf.dumps(m))
        print(f"{target}：{len(files)} 个文件，补丁 {len(patches)} 个 → {out}")
        uploads = [installer, *(out / p["name"] for p in patches.values())]
    else:
        app = dist / ("SimpleQuant.app" if system.MACOS else "SimpleQuant")
        stem = f"SimpleQuant-{version}-{target}"
        archive = dist / f"{stem}.tar.gz"
        if not app.is_dir() or not archive.exists():
            die(f"没有找到 {app} 或 {archive}，先运行 tools/build_unix.sh")
        files, links = mf.scan_tree(app)
        files = {p.relative_to(app).as_posix(): [mf.sha256_file(p), p.stat().st_size] for p in files}
        patches = make_patches(version, app, files, previous_manifests(version, token, None, target), out, target)
        m = {"app": "SimpleQuant", "version": version, "target": target, "files": files, "links": links,
             "archive": asset_info(archive), "patches": patches}
        (out / mf.manifest_name(target)).write_bytes(mf.dumps(m))
        print(f"{target}：{len(files)} 个文件，{len(links)} 个符号链接，补丁 {len(patches)} 个 → {out}")
        uploads = [archive, *(out / p["name"] for p in patches.values())]
        if (dmg := dist / f"{stem}.dmg").exists():
            uploads.insert(0, dmg)

    if not upload_to_release:
        return
    if not token:
        die("没有 GITHUB_TOKEN")
    s = github(token)
    tag = f"v{version}"
    for _ in range(20):          # 草稿由 release.py 在推送标签之前建好；以防万一多等一会儿
        rel = find_release(s, tag)
        if rel:
            break
        time.sleep(30)
    else:
        die(f"没有找到 {tag} 的发布草稿（应先在本机运行 release.py）")
    if not rel["draft"]:
        die(f"{tag} 已经发布，不再改动")
    for path in uploads + [out / mf.manifest_name(target)]:      # 清单最后上传：本机看到它就说明文件齐了
        upload_asset(s, find_release(s, tag), path)


def main():
    ap = argparse.ArgumentParser(description="SimpleQuant 发布脚本（默认全云端三平台打包，一步到底）")
    ap.add_argument("command", nargs="?", default="release",
                    choices=["release", "keygen", "build-win", "ci", "publish", "sync-r2"])
    ap.add_argument("--force", action="store_true", help="keygen：覆盖已有密钥")
    ap.add_argument("--draft", action="store_true", help="签完三平台清单后停在草稿，不自动公开")
    ap.add_argument("--local-build", action="store_true", help="兜底：在本机打包 Windows 并上传，仅 macOS / Linux 走 Actions")
    ap.add_argument("--no-upload", action="store_true", help="只在本机打包 Windows 并生成发布文件，不打标签、不上传")
    ap.add_argument("--no-build", action="store_true", help="配合 --local-build：用 dist\\release\\<版本> 里已有的文件上传")
    ap.add_argument("--yes", action="store_true", help="发布前不再确认")
    ap.add_argument("--sign-only", action="store_true", help="跳过建草稿和推标签，直接等 Actions 上传清单后签名")
    ap.add_argument("--upload", action="store_true", help="ci：上传到当前标签的发布草稿")
    ap.add_argument("--publish", action="store_true", help="兼容旧参数（现已默认一步到底公开，可用 --draft 停在草稿）")
    ap.add_argument("--local-r2", action="store_true", help="publish 后由本机同步 R2（默认交由 GitHub Actions 云端同步）")
    ap.add_argument("--skip-tests", action="store_true", help="三平台打包与清单签名完成后不等 GitHub Actions 测试 job，直接公开")
    ap.add_argument("--version", default=None, help="sync-r2：指定版本号（默认同步 GitHub 最新正式版）")
    args = ap.parse_args()
    if args.command == "keygen":
        return keygen(args.force)
    if args.command == "build-win":
        build(__version__)
        return
    if args.command == "ci":
        return ci(args.upload)
    if args.command == "publish":
        return publish(__version__, load_token(), local_r2=args.local_r2, skip_ci_wait=args.skip_tests)
    if args.command == "sync-r2":
        tok = (os.environ.get("SIMPLEQUANT_GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN")
               or (TOKEN_FILE.read_text(encoding="utf-8").strip() if TOKEN_FILE.exists() else None))
        return sync_r2(args.version, tok)

    auto_publish = not args.draft
    if args.sign_only:
        sign_targets(__version__, load_token(), UNIX_TARGETS if args.local_build else ALL_TARGETS)
        return publish(__version__, load_token(), local_r2=args.local_r2, skip_ci_wait=args.skip_tests) if auto_publish else None

    version = __version__
    print(f"SimpleQuant {version}")
    changelog(version)          # 没写更新内容就不必继续
    load_secret()

    if args.no_upload:
        make_release(version, build(version), None)
        return

    token = load_token()
    check_git(version)

    if args.local_build:
        out = OUT_ROOT / version
        if args.no_build:
            if not (out / mf.MANIFEST).exists():
                die(f"{out} 里没有发布文件，去掉 --no-build 重新生成")
        else:
            out = make_release(version, build(version), token)
        mode_desc = "并自动公开" if auto_publish else "（草稿，发布前对外不可见）"
        if not args.yes and input(f"\n将打标签 v{version}、上传 Windows 版并等待 Actions{mode_desc}。继续？[y/N] ").strip().lower() != "y":
            die("已取消")
        upload(version, out, token)
        sign_targets(version, token, UNIX_TARGETS)
    else:
        mode_desc = "，测试通过并签名后自动公开（并由云端同步 R2）" if auto_publish else "，签完名后停在草稿"
        if not args.yes and input(f"\n将创建草稿并推送标签 v{version}，由 GitHub Actions 三平台并行测试与打包{mode_desc}。继续？[y/N] ").strip().lower() != "y":
            die("已取消")
        create_draft_and_tag(version, token)
        sign_targets(version, token, ALL_TARGETS)

    if auto_publish:
        publish(version, token, local_r2=args.local_r2, skip_ci_wait=args.skip_tests)
    else:
        print("检查草稿无误后运行 release.py publish（也可在网页上点 Publish release）。")


if __name__ == "__main__":
    main()
