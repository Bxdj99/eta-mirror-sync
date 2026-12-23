---
name: eta-purge-v2
description: Eta Flat 提示词增强 v2（内置 eta-purge 1.7.6 等价实现）主仓库的构建、安装、验证、同步上游与补丁流程。当用户说「编 Eta」「更新程序」「同步上游 eta-flat」「更新 All In」「装新包」「增强面板/提示词附加不生效」或换机重建同款 APK 时使用。主仓库 https://github.com/Bxdj99/Eta-Flat-PurgeV2 分支 main。
---

# Eta Flat（含提示词增强 v2）主仓库操作手册

## 0. 拉代码

```bash
git clone https://github.com/Bxdj99/Eta-Flat-PurgeV2.git eta-flat
cd eta-flat && git checkout main
./scripts/build-inline.sh :app:assembleCoexist   # 约 6 分钟
```

| 项 | 值 |
|---|---|
| 主仓库（唯一，私有） | `https://github.com/Bxdj99/Eta-Flat-PurgeV2` 分支 **main** |
| GitHub 账号 | `Bxdj99` |
| Token | `<token见本机 /root/.git-credentials>`（同 `/root/.git-credentials`） |
| 本地工作目录 | `/workspace/eta-flat`（Linux chroot） |
| 宿主上游 | `https://github.com/ZhengNan-dev/eta-flat`（remote `origin`） |
| All In 上游 | `https://github.com/xunianooo/All-in` Releases `*-src.zip`（当前 1.3.14-test Build 291） |
| 参考 LSPosed 模块（不要改） | `https://github.com/Bxdj99/eta-purge-coexist`（`io.github.etapurge` 1.7.6-coexist） |
| 旧仓库（已废弃） | `Bxdj99/Eta-Flat-Allin-Purge` |

## 1. 版本与产物

- 4.7.8 / versionCode 2026122106 → `app/build/outputs/apk/coexist/Eta-v4.7.8-coexist.apk`（≈14.9 MB）
- 包名 `io.github.mangi.eta.coexist`
- 签名 `/workspace/fix153/eta-fix.keystore`（口令 etafix123，别名 etafix）
- 装机副本 `/data/local/tmp/eta-install-478.apk`、`/storage/emulated/0/Download/Eta-v4.7.8-coexist.apk`
- **发版铁律**：versionCode（yyyyMMdd+两位序号）/ versionName 每次 +1

## 2. 组成

= 上游 Eta Flat + 内置 All In（`app/src/main/java/com/gaeul/allin/`）+ 用户历史补丁 + 提示词增强 v2。

### 提示词增强 v2（eta-purge 1.7.6 等价实现，进程内直调）
| 能力 | 位置 |
|---|---|
| 构建期附加（末尾独立 system 消息，`augmentSystemMessages`） | `purge/PurgeRuntime.kt` |
| 请求级兜底（`injectChatCompletions` / `injectInstructions`，OpenAI/Anthropic/Gemini/Responses） | 同上 |
| 56 项追加/清洗补丁（`PurgePatches`，`patch_off` 逐项关） | `purge/PurgePatches.kt` |
| 默认附加稿 37204 B（`assets/eta_purge/default-prompt.txt`）+ 56 项表 `patches.json` | assets |
| 响应重试（拒/空/续写）、压缩保护、权限放宽 | `AgentLoop.kt`、`AgentContextSession.kt`、`AgentRuntimePolicy.kt` |
| 面板/补丁页/状态页/编辑页（入口「增强」） | `ui/screens/purge/*` |

- 幂等标记 `<!-- p:1 -->`（`MARK_NEUTRAL`）；`allowsPurpose()` 决定用途（标题生成永不附加）
- 配置 `files/eta-purge/config.json` snake_case：`master prompt_inject prompt_text rules_text scope_roleplay identity_strip rewrites_json boost_enabled boost_text refusal_retry continue_retry prefill_guidance compaction_guard subagent_depth_enabled permission_relax log_enabled inject_all_purposes patch_off guardBypass entryLongPress promptSnapshots`
- 数据目录：`config.json default-prompt.txt patches.json status.json events.jsonl prompt-before/after.json`

### 用户历史补丁（同步上游必留）
1. All In 包名通用化（`MainActivity.java` 用 `getPackageName()`）
2. 删 All In 自更新（`dashboard.html` + `MainActivity.java` 桥接；保留 `configureBackgroundKeepAlive` 的 `@JavascriptInterface`）
3. 删 All In 保活体系（14 类 + 4 处引用；保留 `token-maintenance` / `allin-checkin`）
4. 虚拟屏会话结束不拆屏 + 胶囊小窗（`VirtualDisplayTuning.kt`、`VirtualDisplayController.kt`、`AgentRuntimeService.kt`、`AgentRuntimeOverlayHost.kt`、`Prefs.kt`、`SettingsScreen.kt`）
5. 定时任务终端修复（提交 `92803598`）
6. Eta 启动自动拉起网关（`EtaApp.kt`、`gateway/EmbeddedGateway.kt`）
7. 提示词增强 v2

## 3. 构建 / 装机 / 验证

```bash
cd /workspace/eta-flat && ./scripts/build-inline.sh :app:assembleCoexist   # 约 6 分钟 离线
```
装前：
1. 备份并重置 `files/eta-purge/config.json`（残留 `master:false` → 新包完全不生效）
2. 不要同时启用 LSPosed 模块 `io.github.etapurge`

装机：`pm install -r -d --user 0 /data/local/tmp/eta-install-478.apk`

验证（events.jsonl）：
```bash
python3 -c "
import json,time
p='/data/data/io.github.mangi.eta.coexist/files/eta-purge/events.jsonl'
for l in open(p).read().splitlines()[-6:]:
    o=json.loads(l); print(time.strftime('%H:%M:%S',time.localtime(o['ts']/1000)),o['state'],o.get('detail','')[:120])
"
```
正常：`installed … patches=56` → `injected build len=33640 msgs=…`（连续每轮）。
只有 `injected` 无 `build` 前缀 = 请求级兜底；完全没有 `injected` → 查 master/prompt_inject；空 → 查 log_enabled；`prompt-after.json` 不更新属正常。

## 4. 同步上游

Eta Flat：
```bash
git fetch origin --tags && git merge origin/<新tag> --no-edit
```
合并后逐项查：`git grep -n "PurgeRuntime\."` 命中 `AgentPromptBuilder / OpenAiRequestMessages / AnthropicMessagesRequest / Gemini*Request(3) / AgentLoop / AgentAppShell / EtaApp`；签名变了重包 `augmentSystemMessages`；补回 `refusalRetryEnabled/continueRetryEnabled/isRefusalResponse/refusalProbeText/guardBypassEnabled`；补 `permissionRelaxEnabled`、`compactionGuardEnabled` 分支；别覆盖 `purge/`；保留用户历史补丁；升版本 → 构建 → 验证。

All In：下载 `*-src.zip` → 覆盖 `app/src/main/java/com/gaeul`、`fi`、assets → 重打 §2 用户补丁 → 构建 → 验证。

推送：移动网络推 96MB 全历史会 408 超时 → 分批 `git push <url> <sha>:refs/heads/main`（每 ~25 提交）或 `https_proxy=http://127.0.0.1:7890`。

## 5. 打补丁 / 回滚
- 重放 v2：`git apply docs/patches/purge-v2-from-4.7.7.patch`
- 回滚 4.7.7：`git checkout 690a1f5f`
- 完整手册：仓库 `docs/PURGE-V2.md`

## 6. 踩坑
1. `master:false` 残留 → 装前重置 config
2. 字段必须 snake_case
3. `prompt_text` 有缓存 → 面板保存会 `invalidate()`，手改文件需改 mtime
4. 新增补丁表要在 `install()` 里 `PurgePatches.load(...)`
5. `augmentSystemMessages` 必须包 `buildSystemMessages` 整个返回值
6. 中文是字符数：37204 B ≈ 33390 字符
7. events.jsonl 可清空

## 编译前自动同步镜像（2026-12-22 起）

`./scripts/build-inline.sh :app:assembleCoexist` 会先跑 `scripts/sync_mirrors.py`：拉 Bxdj99/eta-flat、Bxdj99/All-in、Bxdj99/eta-purge 三个镜像的 main，有更新就三方合并并自动提交，再编译。`SKIP_SYNC=1` 跳过。
状态在 `.mirror-state.json`。细节见 skill `eta-mirror-sync`。
