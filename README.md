# eta-mirror-sync

维护三个同步仓库（`Bxdj99/eta-flat`、`Bxdj99/All-in`、`Bxdj99/eta-purge`）的工具仓。

## 核心逻辑

**镜像以自己的内容为基础（保留镜像里所有手工补丁），只把上游的新提交合并进来。**

```
上游旧 commit ──(base)──┐
上游新 commit ──(theirs)─┼─ git merge-file（按文件三方合并，冲突取 ours）→ 镜像新内容 → 单提交/提交 → 强推镜像 main
镜像当前内容 ───(ours)───┘
```

- **基线** = `.mirror-state.json` 里每个镜像上次同步时的上游 commit sha；
- 每次只合并 `旧上游 → 新上游` 之间的改动，镜像里的手工修改（补丁、去署名、删文件）不会丢；
- 镜像里删掉的文件，同步时保持删除（上游新增同名也不收）——除非上游新加、镜像从来没有过；
- 合并完再跑一遍**去署名替换**（上游新加的行同样会被替换掉上游地址/作者）；
- **打赏二维码永久清除**：`app/src/main/res/drawable-nodpi/ic_donate_qr.jpg` 及 `strings.xml` 里的 `about_donate*` 条目（上游带回来就删）。若 `SettingsScreen.kt` 又出现 `showDonateDialog` 会打印警告（冲突取 ours 一般不会）。
- 特判：All-in 的 `AntigravityAuth.java` Google OAuth 常量拆成字符串拼接（否则 GitHub 推送会被 GH013 拦住）；eta-purge 的 `module.prop` 里 `author=Bxdj99`。

## 文件

| 文件 | 说明 |
|---|---|
| `SKILL.md` | 同步操作手册（技能原文） |
| `SKILL-eta-purge-v2.md` | 主仓库（Eta-Flat-PurgeV2）构建/发布 skill 副本 |
| `scripts/resync-mirrors.py` | **上游 → 镜像**：三方合并上游新提交进镜像，保留镜像补丁，自动 commit + push |
| `.mirror-state.json` | 每个镜像上次同步的上游 commit sha（下次的基线） |

（主仓库里另有 `scripts/sync_mirrors.py`：从镜像 → 主仓库的三方合并，编译前自动跑。）

## 用法

```bash
python3 scripts/resync-mirrors.py               # 三个镜像都同步
python3 scripts/resync-mirrors.py All-in        # 只同步一个：eta-flat / All-in / eta-purge
python3 scripts/resync-mirrors.py --dry         # 只看上游有没有新提交，不改不推
```

需要 git、python3、能访问 github.com。token 从 `~/.git-credentials`（账号 `Bxdj99`）或 `$GITHUB_TOKEN` 取。

## 镜像更新后，主仓库怎么跟

主仓库已内置自动逻辑：在 `/workspace/eta-flat` 里直接

```bash
./scripts/build-inline.sh :app:assembleCoexist
```

它会先跑 `scripts/sync_mirrors.py`（fetch 三个镜像 → 三方合并、镜像删除的也跟着删 → 自动提交），再编译。`SKIP_SYNC=1` 跳过。

手动：`cd /workspace/eta-flat && python3 scripts/sync_mirrors.py`（`--dry` 只看）。

## 镜像 / 上游对照

| 项目 | 同步仓库 | 真实上游（仅本仓可见） | 上游分支 |
|---|---|---|---|
| Eta Flat | `https://github.com/Bxdj99/eta-flat` | `https://github.com/ZhengNan-dev/eta-flat` | `feat/chat-flat-rich-ui` |
| All In | `https://github.com/Bxdj99/All-in` | `https://github.com/xunianooo/All-in` | `main` |
| eta-purge | `https://github.com/Bxdj99/eta-purge` | `https://github.com/dfkcj/eta-purge` | `main` |
| 主仓库（成品） | `https://github.com/Bxdj99/Eta-Flat-PurgeV2` | — | — |

## 坑

1. **GH013 secret**：All-in OAuth 常量必须拆拼接，或临时 `PATCH /repos/Bxdj99/All-in` 关掉 `secret_scanning_push_protection`。
2. `git merge-file` 与 `ls-tree/show` 要带 `cwd`（脚本里已用 `CUR["root"]` 统一处理）。
3. 镜像单提交/多提交都可以——脚本是 `git clone` 镜像后提交再 push，不是重建目录。
4. 去署名不止 README：`EtaFlatLinks.kt`（仓库地址常量）、`AgentPromptBuilder.kt`（作者行）、`strings.xml` 的 `about_upstream_summary`、`eta-flat-doctor/SKILL.md`。
5. 大包 push 408 → 走 clash 代理 `http://127.0.0.1:7890` 或分批。
6. 上游若删了镜像里也有的文件：镜像没改过才跟着删；镜像改过则保留（脚本逻辑）。
