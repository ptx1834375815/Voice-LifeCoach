# Voice-LifeCoach（录音人生）


![Overview Architecture](assets/overview.png)

**English** | [中文](#中文说明)

> **Turn Daily Voice Memos into a Structured Personal Knowledge Base Automatically**

An end-to-end, privacy-first local pipeline: record voice memos on your phone → silent HTTP upload to your local server → automatic ASR transcription → daily AI reflection and structured knowledge archiving.

### Workflow
1. **Frictionless Capture**: One-tap mobile recording and background upload (`android/`).
2. **Local Transcription & Supervisor**: Always-on daemon (`lifecoach/supervisor.py`) handles transcription, cleaning, and archiving.
3. **Daily Synthesis**: Extracts actionable todos, key ideas, and structured daily reviews.

---

## 中文说明

> **把每天随口说的话，自动沉淀为结构化个人知识库**

全本地隐私可控的端到端语音复盘工具链：手机随时录音 → 静默上传本地接收端 → 自动语音转写 → AI 每日结构化复盘与灵感归档。

### 核心工作流
1. **无感采集**（`android/`）：手机快捷脚本一键录音并后台上传；
2. **本地守护与转写**（`lifecoach/`）：常驻 `supervisor` 自动转写、清洗、归档；
3. **每日复盘**：自动提炼今日核心想法、待办清单与长期洞见。

---

## License & Commercial Use / 协议与商业授权

- **Open Source (AGPL-3.0)**: Free for academic, personal, and open-source use under **GNU AGPL v3.0**. Any modified version or network service deployment must also be open-sourced under AGPL-3.0.
- **Commercial License**: If your company/organization wishes to use this project in a **closed-source / proprietary** product or requires **custom deployment & consulting**, please open a GitHub Issue or contact the author for a commercial license.
- **开源协议（AGPL-3.0）**：个人学习、科研及开源项目可免费使用；任何修改、二次分发或作为网络服务部署，均须同样按 AGPL-3.0 开源。
- **商业闭源授权**：企业或机构如需**闭源商用、私有化部署或定制开发**，请通过 GitHub Issue 或作者主页联系获取商业授权。
