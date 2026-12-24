"""Quicksilver updates from its GitHub releases.
The newest release with a package for this kind of install is read from GitHub's public API; a download is only installed if its SHA-256 matches the digest GitHub lists for it.
Packaged installs (.deb, Arch package) are updated through the package manager with pkexec; a per-user install gets the release page.
    python3 updater.py check | install | --selftest"""
import hashlib, json, os, re, shutil, subprocess, sys, tempfile, urllib.request

REPO = "metalllworks/Quicksilver"
API = f"https://api.github.com/repos/{REPO}/releases?per_page=50"
HERE = os.path.dirname(os.path.abspath(__file__))


def vtuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", v)) or (0,)


def page(version):
    return f"https://github.com/{REPO}/releases/tag/v{version}"


def newest(releases, kind):
    """The newest published release that has a package for this kind of install: (version, {asset name: (url, sha256, size)}). Some releases
    are for other systems only. Mercury and per-user installs go by the .deb, which every Linux release has."""
    best = "0", {}
    for d in releases:
        v = d["tag_name"].lstrip("v")
        if d.get("draft") or d.get("prerelease") or vtuple(v) <= vtuple(best[0]):
            continue
        assets = {a["name"]: (a["browser_download_url"], (a.get("digest") or "").removeprefix("sha256:"), a["size"]) for a in d.get("assets", [])}
        if pick(v, assets, kind if kind == "pacman" else "deb"):
            best = v, assets
    return best


def latest(kind=None, timeout=20):
    rq = urllib.request.Request(API, headers={"Accept": "application/vnd.github+json", "User-Agent": "Quicksilver-updater"})
    return newest(json.load(urllib.request.urlopen(rq, timeout=timeout)), kind or install_kind())


def install_kind():
    """mercury, deb, pacman or user: how this copy of Quicksilver was installed. On Mercury it is updated with the system."""
    if HERE == "/usr/lib/quicksilver" and os.path.exists("/usr/lib/mercury/cinnabar-update"):
        return "mercury"
    if not HERE.startswith("/usr/"):
        return "user"
    me = os.path.join(HERE, "quicksilver.py")
    if shutil.which("dpkg") and subprocess.run(["dpkg", "-S", me], capture_output=True).returncode == 0:
        return "deb"
    if shutil.which("pacman") and subprocess.run(["pacman", "-Qo", me], capture_output=True).returncode == 0:
        return "pacman"
    return "user"


def pick(version, assets, kind):
    want = {"deb": f"quicksilver_{version}_all.deb", "pacman": f"quicksilver-{version}-1-any.pkg.tar.zst"}.get(kind)
    return (want, *assets[want]) if want in assets else None


def download(url, sha, size, dest):
    """Fetches url to dest; raises if it is bigger than listed or its SHA-256 is not the listed one."""
    if not re.fullmatch(r"[0-9a-f]{64}", sha or ""):
        raise ValueError("GitHub didn't list a checksum for this file, so it wasn't installed.")
    h, n = hashlib.sha256(), 0
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Quicksilver-updater"}), timeout=60) as r, open(dest, "wb") as f:
        while chunk := r.read(1 << 16):
            n += len(chunk)
            if n > size:
                raise ValueError("The download is bigger than the release says. Nothing was installed.")
            h.update(chunk); f.write(chunk)
    if n != size or h.hexdigest() != sha:
        os.remove(dest)
        raise ValueError("The download doesn't match the release's checksum. Nothing was installed.")
    return dest


def install(version, assets, kind=None):
    """Downloads, checks and installs the update. Returns the package manager's result."""
    kind = kind or install_kind()
    a = pick(version, assets, kind)
    if not a:
        raise ValueError(f"Release {version} has no package for this kind of install ({kind}).")
    name, url, sha, size = a
    d = tempfile.mkdtemp(prefix="qs-update-"); os.chmod(d, 0o755)
    path = download(url, sha, size, os.path.join(d, name)); os.chmod(path, 0o644)
    cmd = (["apt-get", "install", "-y", "--allow-downgrades", path] if kind == "deb" else ["pacman", "-U", "--noconfirm", path])
    r = subprocess.run(cmd if os.geteuid() == 0 else ["pkexec"] + cmd, capture_output=True, text=True)
    shutil.rmtree(d, ignore_errors=True)
    return r


def selftest():
    import http.server, threading
    assert vtuple("v2.10.0") > vtuple("2.9.9") > vtuple("2.1") and vtuple("2.1.0") == (2, 1, 0)
    body = b"quicksilver package" * 100
    srv = http.server.HTTPServer(("127.0.0.1", 0), type("H", (http.server.BaseHTTPRequestHandler,), {
        "do_GET": lambda s: (s.send_response(200), s.end_headers(), s.wfile.write(body)), "log_message": lambda *a: None}))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url, good = f"http://127.0.0.1:{srv.server_port}/p", hashlib.sha256(body).hexdigest()
    t = tempfile.mkdtemp()
    assert open(download(url, good, len(body), os.path.join(t, "ok")), "rb").read() == body
    for sha, size, why in ((good[::-1], len(body), "wrong checksum"), (good, len(body) - 1, "too big"), ("", len(body), "no checksum")):
        try: download(url, sha, size, os.path.join(t, "bad")); raise AssertionError(why + " was accepted")
        except ValueError: pass
    assets = {"quicksilver_2.2.0_all.deb": ("u", "s", 1), "quicksilver-2.2.0-1-any.pkg.tar.zst": ("u2", "s2", 2)}
    assert pick("2.2.0", assets, "deb")[0].endswith(".deb") and pick("2.2.0", assets, "pacman")[1] == "u2" and pick("2.2.0", assets, "user") is None
    rel = lambda v, *names, **k: {"tag_name": "v" + v, "assets": [{"name": n, "browser_download_url": n, "digest": "sha256:" + good, "size": 1} for n in names], **k}
    deb, arch = "quicksilver_%s_all.deb", "quicksilver-%s-1-any.pkg.tar.zst"
    rels = [rel("2.5.0", "Quicksilver-Setup.exe"), rel("2.4.9", deb % "2.4.9", draft=True), rel("2.4.8", deb % "2.4.8", prerelease=True), rel("2.3.0", deb % "2.3.0", arch % "2.3.0"),
            rel("2.4.10", deb % "2.4.10"), rel("2.4.4", deb % "2.4.4", arch % "2.4.4")]
    assert [newest(rels, k)[0] for k in ("deb", "pacman", "user", "mercury")] == ["2.4.10", "2.4.4", "2.4.10", "2.4.10"] and newest([], "deb") == ("0", {})
    srv.shutdown(); shutil.rmtree(t); print("updater selftest ok")


if __name__ == "__main__":
    op = sys.argv[1] if len(sys.argv) > 1 else "check"
    if op == "--selftest":
        selftest(); sys.exit(0)
    sys.path.insert(0, HERE)
    cur = re.search(r'^VERSION = "([^"]+)"', open(os.path.join(HERE, "quicksilver.py")).read(), re.M).group(1)
    v, assets = latest()
    print(f"installed {cur} ({install_kind()}), newest {v}")
    if op == "install" and vtuple(v) > vtuple(cur):
        r = install(v, assets); print(r.stdout[-2000:], r.stderr[-2000:]); sys.exit(r.returncode)
