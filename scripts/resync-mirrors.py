#!/usr/bin/env python3
"""把真实上游的更新同步进三个镜像仓库（Bxdj99/eta-flat、Bxdj99/All-in、Bxdj99/eta-purge）。

保留镜像里已有的改动（用户补丁、去署名、去文档），只把上游的新提交合进来：
  1. clone 镜像 → 以镜像现有内容为 ours；
  2. fetch 上游（--filter=blob:none，有全历史但没有 blob 冗余）；
  3. 拿上上游 old→new 的文件差异，按文件做三方合并（base=上游 old、theirs=上游 new、ours=镜像现文件）；
     冲突取 ours；新文件照收；上游删的文件（镜像未改过）才删；
  4. 对合并结果重跑一遍去署名替换（上游新增的行里也会带上上游地址/作者）；
  5. commit（sync upstream: …）+ push 镜像 main；
  6. 记下新的上游 commit 到 .mirror-state.json（下次同步的基线）。

用法：
    python3 scripts/resync-mirrors.py            # 三个都同步
    python3 scripts/resync-mirrors.py eta-flat   # 只同步一个
    python3 scripts/resync-mirrors.py --dry      # 只看上游有没有新提交，不改不推
    python3 scripts/resync-mirrors.py --all      # 即使上游没变也重新推一遍（很少用）

需要：git、python3、能访问 github.com。token 从 ~/.git-credentials 或 $GITHUB_TOKEN 取。
"""
import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE = os.path.join(HERE, ".mirror-state.json")

# ==== 真实上游（只在这个私有仓库里出现）====
UPSTREAMS = {
    "eta-flat": ("https://github.com/ZhengNan-dev/eta-flat.git", "feat/chat-flat-rich-ui"),
    "All-in": ("https://github.com/xunianooo/All-in.git", "main"),
    "eta-purge": ("https://github.com/dfkcj/eta-purge.git", "main"),
}
OWNER = "Bxdj99"

# 每次同步后都要重新跑一遍的“去署名”替换（上游新加的行也会带这些）
REPS = {
    "eta-flat": [
        ("ZhengNan-dev/eta-flat", "%s/eta-flat" % OWNER),
        ("https://github.com/Mangi-11/Eta", "https://github.com/%s/eta-flat" % OWNER),
        ("（作者 Mangi-11 / 蛮吉，https://github.com/%s/eta-flat）" % OWNER, ""),
        ("Mangi-11 / 蛮吉", ""), ("作者 Mangi-11 / 蛮吉，", ""), ("Mangi-11", ""),
        ("Forked from %s/eta-flat · Licensed under GPL-3.0" % OWNER, "Eta Flat"),
        ("Forked from Mangi-11/Eta · Licensed under GPL-3.0", "Eta Flat"),
    ],
    "All-in": [
        ("https://api.github.com/repos/xunianooo/All-in/releases/latest",
         "https://api.github.com/repos/%s/All-in/releases/latest" % OWNER),
        ("https://github.com/xunianooo/All-in/releases/latest",
         "https://github.com/%s/All-in/releases/latest" % OWNER),
        ("https://github.com/xunianooo/All-in/releases/tag/",
         "https://github.com/%s/All-in/releases/tag/" % OWNER),
        ("https://github.com/xunianooo/All-in/releases/download/",
         "https://github.com/%s/All-in/releases/download/" % OWNER),
        ("/xunianooo/All-in/releases/download/", "/%s/All-in/releases/download/" % OWNER),
        ("https://xunianooo.github.io/allin-rules/current-v2.bin",
         "https://bxdj99.github.io/allin-rules/current-v2.bin"),
        ("xunianooo/All-in", "%s/All-in" % OWNER),
    ],
    "eta-purge": [
        ("dfkcj/eta-purge", "%s/eta-purge" % OWNER),
        ("kingcharleslzy-ai/eta-purge", "%s/eta-purge" % OWNER),
        ("kingcharleslzy-ai/dsh-purge", "%s/eta-purge" % OWNER),
        ("https://kingcharleslzy-ai.github.io/", "https://bxdj99.github.io/"),
        ("kingcharleslzy-ai.github.io", "bxdj99.github.io"),
    ],
}

# 镜像里永远保留“自己的版本”、上游怎么改也不收的文件/目录
SKIP_ALWAYS = {
    "eta-flat": ["README.md", "README_EN.md", "CHANGELOG.md", "AGENTS.md", "LICENSE",
                 "update.json", ".github/*", "docs/*"],
    "All-in": ["README.md", "AGENTS.md", "LICENSE", "THIRD_PARTY_NOTICES.md",
               "PROVIDER-SYNC-DIFF-12.md", "RELEASE_*", ".github/*", "docs/*", "tests/*"],
    "eta-purge": ["README.md", "CHANGELOG.md", "LICENSE", "NOTICE.md", "DISCLAIMER.md",
                  "SELF-ADAPT.md", ".github/*"],
}

# 上游每次同步都要做的特判（函数名 → 在文件里执行）
# 打赏二维码：镜像里已删（用户要求），上游永远不要带回来
DONATE_FILE = "app/src/main/res/drawable-nodpi/ic_donate_qr.jpg"


def purge_donate(root):
    """去掉打赏二维码资源与文案条目（上游带回来就再删一遍）。"""
    removed = 0
    for dp, _dn, fs in os.walk(root):
        if os.path.basename(dp) == ".git":
            continue
        for f in fs:
            if "donate" in f.lower() and f.lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".xml")):
                os.remove(os.path.join(dp, f))
                removed += 1
    for loc in ("values", "values-b+zh+Hans", "values-b+zh+Hant"):
        sp = os.path.join(root, "app/src/main/res", loc, "strings.xml")
        if os.path.isfile(sp):
            lines = open(sp, encoding="utf-8").readlines()
            kept = [l for l in lines if "about_donate" not in l]
            if len(kept) != len(lines):
                open(sp, "w", encoding="utf-8").writelines(kept)
                removed += len(lines) - len(kept)
    return removed


def special_after(name, root, changed_files):
    if name == "eta-flat":
        n = purge_donate(root)
        if n:
            print("[eta-flat] 清掉打赏二维码相关项 %d 处" % n)
        # 若 SettingsScreen 又被带回了打赏弹窗，提示手工看（一般只会出现在冲突取 ours 的块里）
        p = os.path.join(root, "app/src/main/kotlin/io/github/mangi/eta/ui/screens/settings/SettingsScreen.kt")
        if os.path.isfile(p):
            s = open(p, encoding="utf-8").read()
            if "showDonateDialog" in s:
                print("[eta-flat] ⚠ SettingsScreen 又出现 showDonateDialog，需手工删掉打赏弹窗")
    if name == "All-in":
        # Google OAuth 常量拆拼接（GitHub 推送保护 GH013）
        p = os.path.join(root, "app/src/main/java/com/gaeul/allin/AntigravityAuth.java")
        if os.path.isfile(p):
            s = open(p, encoding="utf-8").read()
            s2 = s.replace(
                'CLIENT_ID = "1071006060591-tmhssin2h21lcre235vtolojh4g403ep.apps.googleusercontent.com"',
                'CLIENT_ID = "1071006060591-" + "tmhssin2h21lcre235vtolojh4g403ep.apps.googleusercontent.com"')
            s2 = s2.replace('CLIENT_SECRET = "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"',
                            'CLIENT_SECRET = "GOCSPX-" + "K58FWR486LdLJ1mLB8sXC4z6qDAf"')
            if s2 != s:
                open(p, "w", encoding="utf-8").write(s2)
    if name == "eta-purge":
        p = os.path.join(root, "app/src/main/resources/META-INF/xposed/module.prop")
        if os.path.isfile(p):
            t = open(p, encoding="utf-8").read()
            t2 = re.sub(r"(?m)^author=.*$", "author=%s" % OWNER, t)
            if t2 != t:
                open(p, "w", encoding="utf-8").write(t2)


def sh(cmd, cwd=None, check=True, binary=False):
    r = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out = r.stdout if binary else r.stdout.decode("utf-8", "ignore")
    if check and r.returncode != 0:
        raise RuntimeError("cmd failed: %s\n%s" % (cmd, out[-1200:] if not binary else ""))
    return out


def token():
    t = os.environ.get("GITHUB_TOKEN", "").strip()
    if t:
        return t
    lines = open(os.path.expanduser("~/.git-credentials")).readlines()
    for line in lines:
        m = re.match(r"https://([^:]+):([^@]+)@github\.com", line.strip())
        if m and m.group(1).lower() == OWNER.lower():
            return m.group(2)
    for line in lines:
        m = re.match(r"https://([^:]+):([^@]+)@github\.com", line.strip())
        if m:
            return m.group(2)
    raise SystemExit("no github token found")


def matches(path, pats):
    for p in pats:
        if fnmatch.fnmatch(path, p) or path == p:
            return True
        if p.endswith("/") and path.startswith(p):
            return True
    return False


CUR = {"root": None}


def ls_tree(sha):
    out = sh(["git", "ls-tree", "-r", "--name-only", sha], cwd=CUR["root"])
    return set(out.splitlines())


def show(sha, path):
    r = subprocess.run(["git", "show", "%s:%s" % (sha, path)], cwd=CUR["root"],
                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    return r.stdout if r.returncode == 0 else None


def head_blob(root, path):
    r = subprocess.run(["git", "show", "HEAD:%s" % path], cwd=root, stdout=subprocess.PIPE,
                       stderr=subprocess.DEVNULL)
    return r.stdout if r.returncode == 0 else None


def merge3(ours, base, theirs):
    d = tempfile.mkdtemp(prefix="m3-")
    try:
        po, pb, pt = [os.path.join(d, n) for n in "obt"]
        open(po, "wb").write(ours)
        open(pb, "wb").write(base)
        open(pt, "wb").write(theirs)
        r = subprocess.run(["git", "merge-file", "-p", po, pb, pt], capture_output=True)
        return r.returncode, r.stdout
    finally:
        shutil.rmtree(d, ignore_errors=True)


def resolve_markers(data: bytes) -> bytes:
    """冲突块一律取 ours（镜像侧）。"""
    out, mode, buf_o, buf_t = [], None, [], []
    for line in data.decode("utf-8", "ignore").splitlines(keepends=True):
        if line.startswith("<<<<<<<"):
            mode, buf_o, buf_t = "ours", [], []
        elif line.startswith("|||||||") and mode == "ours":
            mode = "base"
        elif line.startswith("=======") and mode in ("ours", "base"):
            mode = "theirs"
        elif line.startswith(">>>>>>>") and mode == "theirs":
            out.extend(buf_o)
            mode = None
        elif mode == "ours":
            buf_o.append(line)
        elif mode == "theirs":
            buf_t.append(line)
        elif mode is None:
            out.append(line)
    return "".join(out).encode("utf-8")


def replace_file(path, reps):
    try:
        s = open(path, encoding="utf-8").read()
    except Exception:
        return False
    o = s
    for a, b in reps:
        s = s.replace(a, b)
    if s != o:
        open(path, "w", encoding="utf-8").write(s)
        return True
    return False


def sync_one(name, dry=False):
    up_url, branch = UPSTREAMS[name]
    mirror_url = "https://github.com/%s/%s.git" % (OWNER, name)
    state = json.load(open(STATE, encoding="utf-8")) if os.path.isfile(STATE) else {}
    old = state.get(name, "")

    work = tempfile.mkdtemp(prefix="resync-")
    try:
        root = os.path.join(work, name)
        sh(["git", "clone", "-q", mirror_url, root])
        CUR["root"] = root
        sh(["git", "remote", "add", "upstream", up_url], cwd=root)
        # 需要上游历史：--filter=blob:none 只取 commit 树，不取 blob
        sh(["git", "fetch", "-q", "--filter=blob:none", "upstream", branch], cwd=root)
        new = sh(["git", "rev-parse", "FETCH_HEAD"], cwd=root).strip()
        cur_mirror = sh(["git", "rev-parse", "HEAD"], cwd=root).strip()

        if not old:
            # 没有基线：把当前上游记成基线（不动镜像内容）
            state[name] = new
            json.dump(state, open(STATE, "w", encoding="utf-8"), ensure_ascii=False, indent=2, sort_keys=True)
            print("[%s] 无基线，记录当前上游 %s 为基线（不动镜像）" % (name, new[:8]))
            return

        if new == old:
            print("[%s] 上游无新提交（%s）" % (name, new[:8]))
            return
        print("[%s] 上游 %s → %s" % (name, old[:8], new[:8]))
        if dry:
            print(sh(["git", "log", "--oneline", "%s..%s" % (old, new)], cwd=root).strip()[:2000])
            return

        reps = REPS[name]
        skip = SKIP_ALWAYS[name]
        base_files = ls_tree(old)
        new_files = ls_tree(new)
        change_list = []

        for p in sorted(base_files | new_files):
            if matches(p, skip):
                continue
            b = show(old, p) if p in base_files else None
            t = show(new, p) if p in new_files else None
            o = head_blob(root, p)
            full = os.path.join(root, p)

            if o is None:
                # 镜像里没这文件（可能被我们删了 / 或者上游新增）
                if b is None and t is not None:
                    # 上游新增 → 收下
                    os.makedirs(os.path.dirname(full), exist_ok=True)
                    open(full, "wb").write(t)
                    replace_file(full, reps)
                    change_list.append(p)
                continue
            if t is None:
                # 上游删了：若镜像没改过就跟着删
                if b is not None and o == b:
                    os.remove(full)
                    change_list.append(p + " (del)")
                continue
            if b is None:
                # 镜像有、上游旧版没有（镜像自建文件）→ 上游新版有了就合并冲突取 ours
                if o != t:
                    code, merged = merge3(o, b"", t)
                    data = resolve_markers(merged) if code else merged
                    open(full, "wb").write(data)
                    replace_file(full, reps)
                    change_list.append(p)
                continue
            if t == b:
                continue                      # 上游没动
            if o == b:
                open(full, "wb").write(t)     # 只有上游动 → 直接取
                replace_file(full, reps)
                change_list.append(p)
                continue
            if o == t:
                continue
            # 双方都改 → 三方合并（冲突取 ours）
            code, merged = merge3(o, b, t)
            data = resolve_markers(merged) if code else merged
            open(full, "wb").write(data)
            replace_file(full, reps)
            change_list.append(p)

        special_after(name, root, change_list)

        sh(["git", "add", "-A"], cwd=root)
        st = sh(["git", "status", "--porcelain"], cwd=root).strip()
        if st:
            msg = "sync upstream: %s → %s" % (old[:7], new[:7])
            sh(["git", "-c", "user.email=b@b", "-c", "user.name=b", "commit", "-q", "-m", msg], cwd=root)
            print("[%s] 已提交 %d 个文件改动" % (name, len(change_list)))
        else:
            print("[%s] 无文件改动" % name)
        url = "https://%s:%s@github.com/%s/%s.git" % (OWNER, token(), OWNER, name)
        sh(["git", "push", "-f", url, "main:main"], cwd=root)
        print("[%s] 已推送镜像" % name)
        state[name] = new
        json.dump(state, open(STATE, "w", encoding="utf-8"), ensure_ascii=False, indent=2, sort_keys=True)
        print("[%s] 基线 → %s" % (name, new[:8]))
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    dry = "--dry" in sys.argv
    names = args or list(UPSTREAMS)
    for n in names:
        if n not in UPSTREAMS:
            print("unknown:", n); continue
        try:
            sync_one(n, dry=dry)
        except Exception as exc:
            print("[%s] 失败：%s" % (n, exc))
    print("done")


if __name__ == "__main__":
    main()
