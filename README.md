# Voice-LifeCoach（录音人生）

> **Turn Daily Voice Memos into a Structured Personal Knowledge Base Automatically**
>
> 手机随时录音 → 自动上传本地接收端 → 语音转写 → AI 每日结构化复盘与灵感沉淀。把每天碎片化的思考自动变成可检索的个人知识库。

## 核心工作流
1. **无感采集**：手机快捷指令 / App 一键录音并静默上传至本地 HTTP 接收服务；
2. **自动转写与清洗**：后台 `supervisor` 守护进程自动转写、去口癖、按主题归档；
3. **每日复盘**：自动提炼今日核心想法、待办事项与长期洞见。

## 目录结构
```
lifecoach/    # 服务端 Python 包：上传接收、转写、守护、每日复盘、飞书推送
android/      # Termux 手机端：录音守护、看门狗、上传队列（纯 shell）
tests/        # 离线 e2e / 真实链路演练脚本（测试音频需自备，不入库）
start.sh / stop.sh / status.sh / rotate_token.sh
```

## 快速开始
```bash
cp .env.example .env   # 填入令牌、whisper 与 LLM 配置（严禁提交 .env）
./start.sh             # 起本地接收 + 转写守护
# 手机端：把 android/ 拷进 Termux，按 setup_xiaomi.sh 提示配置 ~/.lifecoach.env
```

## 安全声明
本仓库仅开源纯工具链框架，不包含任何个人录音与隐私数据；测试音频请用 `LIFECOACH_TEST_WAVS` 指向你自己的素材。
