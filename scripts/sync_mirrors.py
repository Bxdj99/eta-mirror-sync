#!/usr/bin/env python3
"""编译前同步三个镜像仓库（Bxdj99/eta-flat、Bxdj99/All-in、Bxdj99/eta-purge）到本仓库。

用法：
    python3 scripts/sync_mirrors.py          # 同步（有改动会自动 commit）
    python3 scripts/sync_mirrors.py --dry    # 只看有没有新提交，不改文件

状态文件 .mirror-state.json 记录每个镜像上次同步进来的 commit sha（三方合并的基线）。
没有新提交时什么都不做（很快返回）。
"""
import fnmatch
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE = os.path.join(ROOT, ".mirror-state.json")

MIRRORS = {
    "eta-flat": "https://github.com/Bxdj99/eta-flat.git",
    "all-in": "https://github.com/Bxdj99/All-in.git",
    "eta-purge": "https://github.com/Bxdj99/eta-purge.git",
}

# eta-flat 冲突时按块取 ours（保我们自己的改动）。未列出的文件冲突也默认 ours。
EF_OURS_GLOBS = [
    "README.md",
    "app/src/main/res/values*/strings*.xml",
    "app/src/main/kotlin/io/github/mangi/eta/ui/screens/settings/SettingsScreen.kt",
    "app/src/main/kotlin/io/github/mangi/eta/ui/app/AgentAppRoot.kt",
    "app/src/main/kotlin/io/github/mangi/eta/ui/app/AgentAppShell.kt",
    "app/src/main/kotlin/io/github/mangi/eta/ui/navigation/AppRoute.kt",
    "app/src/main/kotlin/io/github/mangi/eta/EtaApp.kt",
    "app/src/main/kotlin/io/github/mangi/eta/agent/model/AgentLoop.kt",
    "app/src/main/kotlin/io/github/mangi/eta/agent/model/AgentPromptBuilder.kt",
]
# build.gradle.kts 冲突时取 theirs（拿上游新依赖），之后把我们的 versionCode/versionName 抄回来
EF_VERSION_RESTORE = "app/build.gradle.kts"

# 这些文件是我们主动删掉的（主动删了就不要被上游“复活”）
EF_OUR_DELETED = {
    "app/src/main/kotlin/io/github/mangi/eta/data/update/AppUpdateManager.kt",
    "app/src/main/kotlin/io/github/mangi/eta/data/update/AppUpdateChecker.kt",
    "app/src/main/kotlin/io/github/mangi/eta/ui/components/AppUpdateDialog.kt",
    "app/src/test/kotlin/io/github/mangi/eta/data/update/AppUpdateCheckerTest.kt",
    "app/src/test/kotlin/io/github/mangi/eta/data/update/AppUpdateManagerTest.kt",
}

AI_PREFIXES = (
    "app/src/main/java/com/gaeul/allin/",
    "app/src/main/java/fi/",
    "app/src/main/assets/",
)
# All-in 里我们主动删掉的类（保活体系 + 自更新）——上游还在就继续不取
AI_NEVER = {
    "AppUpdateCore.java", "AppUpdateJobService.java", "AppUpdateManager.java",
    "AppUpdateTransport.java", "BackgroundKeepAlive.java", "BootReceiver.java",
    "GatewayKeepAlivePolicy.java", "GatewayTileService.java",
    "KeepAliveAccessibilityService.java", "KeepAliveJobService.java",
    "KeepAliveReceiver.java", "KeepAliveScheduler.java", "RecoveryPolicy.java",
    "RootKeepAlive.java",
}


def run(*args, cwd=ROOT, check=False, binary=False):
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True)
    if r.returncode != 0 and check:
        raise SystemExit("git %s failed: %s" % (" ".join(args), r.stderr.decode("utf-8", "ignore")[:400]))
    if binary:
        return r.returncode, r.stdout
    return r.returncode, r.stdout.decode("utf-8", "ignore")


def sha_of(ref):
    code, out = run("rev-parse", ref)
    return out.strip() if code == 0 else ""


def ls_tree(sha):
    code, out = run("ls-tree", "-r", "--name-only", sha)
    return set(out.splitlines()) if code == 0 else set()


def show(sha, path):
    code, data = run("show", "%s:%s" % (sha, path), binary=True)
    return data if code == 0 else None


def head_blob(path):
    code, data = run("show", "HEAD:%s" % path, binary=True)
    return data if code == 0 else None


def read_state():
    if os.path.isfile(STATE):
        try:
            return json.load(open(STATE, encoding="utf-8"))
        except Exception:
            pass
    return {}


def write_state(state):
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")


def fetch(url):
    code, out = run("fetch", "--quiet", url, "main")
    if code != 0:
        raise RuntimeError("fetch %s failed: %s" % (url, out[:200]))
    return sha_of("FETCH_HEAD")


def merge3(ours, base, theirs):
    """git merge-file -p → (conflict_count, merged_text_bytes)."""
    d = tempfile.mkdtemp(prefix="merge3-")
    try:
        po, pb, pt = [os.path.join(d, n) for n in ("o", "b", "t")]
        open(po, "wb").write(ours)
        open(pb, "wb").write(base)
        open(pt, "wb").write(theirs)
        r = subprocess.run(["git", "merge-file", "-p", po, pb, pt], capture_output=True)
        return r.returncode, r.stdout
    finally:
        for p in os.listdir(d):
            try:
                os.remove(os.path.join(d, p))
            except OSError:
                pass
        os.rmdir(d)


def resolve_markers(data: bytes, prefer: str) -> bytes:
    """把冲突块按 prefer（'ours'/'theirs'）解决。"""
    text = data.decode("utf-8", "ignore")
    out, mode, ours_buf, theirs_buf = [], None, [], []
    for line in text.splitlines(keepends=True):
        if line.startswith("<<<<<<<"):
            mode, ours_buf, theirs_buf = "ours", [], []
            continue
        if line.startswith("|||||||") and mode == "ours":
            mode = "base"
            continue
        if line.startswith("=======") and mode in ("ours", "base"):
            mode = "theirs"
            continue
        if line.startswith(">>>>>>>") and mode == "theirs":
            out.extend(ours_buf if prefer == "ours" else theirs_buf)
            mode = None
            continue
        if mode == "ours":
            ours_buf.append(line)
        elif mode == "theirs":
            theirs_buf.append(line)
        elif mode is None:
            out.append(line)
    return "".join(out).encode("utf-8")


def matches(path, globs):
    return any(fnmatch.fnmatch(path, g) for g in globs)


def write_file(path, data: bytes):
    full = os.path.join(ROOT, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "wb") as f:
        f.write(data)


def delete_file(path):
    full = os.path.join(ROOT, path)
    if os.path.isfile(full):
        os.remove(full)


def restore_version_lines(new_text: str, old_text: str) -> str:
    """把 ours 的 versionCode/versionName 两行抄回 theirs 的文本里。"""
    ours_lines = [l for l in old_text.splitlines() if ("versionCode" in l or "versionName" in l) and "=" in l]
    out = []
    for line in new_text.splitlines():
        if ("versionCode" in line or "versionName" in line) and "=" in line and ours_lines:
            out.append(ours_lines.pop(0))
        else:
            out.append(line)
    return "\n".join(out) + ("\n" if new_text.endswith("\n") else "")


def sync_eta_flat(old_sha, new_sha):
    """返回 (changed_files, conflicts_autoresolved)。"""
    changed = 0
    base_files = ls_tree(old_sha) if old_sha else set()
    new_files = ls_tree(new_sha)
    paths = sorted(base_files | new_files)
    for p in paths:
        if p.startswith(".github/") and p.endswith(".md"):
            continue
        b = show(old_sha, p) if p in base_files else None
        t = show(new_sha, p) if p in new_files else None
        o = head_blob(p)
        if o is None and p in EF_OUR_DELETED:
            continue            # 我们主动删的，别复活
        if t is None:
            # 镜像里删了该文件 → 主仓库跟着删（不管主仓库改没改过，镜像为准）
            if b is not None and o is not None:
                delete_file(p); changed += 1
            continue
        if o is None:
            # 上游新增 → 收下（我们删过的除外）
            write_file(p, t); changed += 1
            continue
        if b is None:
            if o != t:
                write_file(p, t); changed += 1
            continue
        if t == b:
            continue            # 上游没动
        if o == b:
            write_file(p, t); changed += 1   # 只有上游动 → 直接取
            continue
        if o == t:
            continue
        # 双方都改了 → 三方合并
        code, merged = merge3(o, b, t)
        if code == 0:
            write_file(p, merged); changed += 1
        else:
            prefer = "theirs" if p == EF_VERSION_RESTORE else "ours"
            resolved = resolve_markers(merged, prefer)
            if p == EF_VERSION_RESTORE:
                resolved_txt = restore_version_lines(resolved.decode("utf-8", "ignore"), o.decode("utf-8", "ignore"))
                resolved = resolved_txt.encode("utf-8")
            write_file(p, resolved); changed += 1
    return changed


def sync_all_in(old_sha, new_sha):
    changed = 0
    base_files = {p for p in ls_tree(old_sha) if p.startswith(AI_PREFIXES)} if old_sha else set()
    new_files = {p for p in ls_tree(new_sha) if p.startswith(AI_PREFIXES)}
    for p in sorted(base_files | new_files):
        name = os.path.basename(p)
        if name in AI_NEVER:
            continue
        b = show(old_sha, p) if p in base_files else None
        t = show(new_sha, p) if p in new_files else None
        o = head_blob(p)
        if o is None and p not in base_files:
            # 新文件（可能是上游新增）
            if t is not None:
                write_file(p, t); changed += 1
            continue
        if o is None:
            continue   # 我们删了 → 保持删除
        if t is None:
            # 镜像删了 → 主仓库跟着删
            if b is not None and o is not None:
                delete_file(p); changed += 1
            continue
        if b is None:
            if o != t:
                write_file(p, t); changed += 1
            continue
        if t == b:
            continue
        if o == b:
            write_file(p, t); changed += 1
            continue
        if o == t:
            continue
        code, merged = merge3(o, b, t)
        if code == 0:
            write_file(p, merged); changed += 1
        else:
            write_file(p, resolve_markers(merged, "ours")); changed += 1
    return changed


def sync_eta_purge(old_sha, new_sha):
    changed = 0
    mapping = {
        "app/src/main/assets/patches.json": "app/src/main/assets/eta_purge/patches.json",
        "app/src/main/assets/default_prompt.txt": "app/src/main/assets/eta_purge/default-prompt.txt",
    }
    for src, dst in mapping.items():
        t = show(new_sha, src)
        if t is None:
            continue
        cur = head_blob(dst)
        if cur != t:
            write_file(dst, t); changed += 1
    return changed


def main():
    dry = "--dry" in sys.argv
    state = read_state()
    results = []

    try:
        new_ef = fetch(MIRRORS["eta-flat"])
        new_ai = fetch(MIRRORS["all-in"])
        new_up = fetch(MIRRORS["eta-purge"])
    except Exception as exc:
        print("[sync] 取镜像失败，跳过：%s" % exc)
        return 0

    old_ef = state.get("eta-flat", "")
    old_ai = state.get("all-in", "")
    old_up = state.get("eta-purge", "")

    if dry:
        print("[sync] eta-flat %s → %s" % (old_ef[:7] or "无", new_ef[:7]))
        print("[sync] all-in   %s → %s" % (old_ai[:7] or "无", new_ai[:7]))
        print("[sync] eta-purge %s → %s" % (old_up[:7] or "无", new_up[:7]))
        return 0

    changed = 0
    if new_ef != old_ef:
        if old_ef:
            changed += sync_eta_flat(old_ef, new_ef)
        else:
            print("[sync] eta-flat 首次同步（无基线），跳过合并")
    if new_ai != old_ai:
        if old_ai:
            changed += sync_all_in(old_ai, new_ai)
        else:
            print("[sync] all-in 首次同步（无基线），跳过合并")
    if new_up != old_up:
        changed += sync_eta_purge(old_up, new_up)

    state.update({"eta-flat": new_ef, "all-in": new_ai, "eta-purge": new_up})
    write_state(state)

    if changed:
        run("add", "-A")
        msg = "sync: 镜像同步 eta-flat %s / all-in %s / eta-purge %s" % (
            new_ef[:7], new_ai[:7], new_up[:7])
        code, out = run("-c", "user.email=b@b", "-c", "user.name=b", "commit", "-q", "-m", msg)
        print("[sync] 已提交：%s（%d 个文件）" % (msg, changed))
    else:
        print("[sync] 镜像无变化")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # 同步失败不阻断编译
        print("[sync] 同步异常，跳过：%s" % exc)
        sys.exit(0)
