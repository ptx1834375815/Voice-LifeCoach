# Digital Secretary / 数字秘书 (`Voice-LifeCoach`)

**English** | [中文](#中文说明)

![Overview Architecture](assets/overview.png)

> **Your 24/7 Local AI Chief of Staff: Continuous Voice Capture → Personal History → 30-Minute Actionable Guidance**

A privacy-first, local-first **Digital Secretary** system: continuously capture your spoken thoughts on mobile, automatically transcribe and archive them into a searchable personal `History`, and receive **proactive 30-minute push guidance** telling you what to do next based on your real-time progress and goals.

### Core Loop
1. **Real-Time Capture (`android/`)**: Always-on mobile recording with silent background upload to your local server.
2. **Personal History (`lifecoach/transcribe.py` + `pipeline.py`)**: Automatic local transcription and continuous timeline archiving.
3. **30-Minute Proactive Guidance (`lifecoach/advisor.py` + `push.py`)**: Evaluates your recent history against your priorities every 30 minutes and pushes concise "next-step" reminders to your phone/Feishu.

---

## 中文说明

> **数字秘书：24 小时随身实时录音 → 沉淀个人 History → 每半小时主动提醒“下一步该做什么”**

一套全本地、隐私可控的**个人 AI 数字秘书（Digital Secretary）**系统：通过手机全天候实时录音与静默上传，自动转写并构建连续的个人 `History` 时间线；后台守护进程每隔 **30 分钟**结合你刚刚说过的话、做过的事与既定目标进行推演，主动向你的手机/飞书推送清晰、可执行的下一步行动指导。

### 核心闭环
1. **实时随身采集（`android/`）**：手机全天候分段录音，后台静默回传至本地接收端；
2. **个人 History 沉淀（`lifecoach/`）**：本地自动语音转写、去噪归档，形成可检索的个人数字时间线；
3. **每 30 分钟主动指导（`advisor.py` + `push.py`）**：基于最新 History 识别偏航与卡点，每半小时主动推送一条精炼的下一步行动建议，形成持续纠偏闭环。

---

## License & Commercial Use / 协议与商业授权

- **Open Source (AGPL-3.0)**: Free for academic, personal, and open-source use under **GNU AGPL v3.0**. Any modified version or network service deployment must also be open-sourced under AGPL-3.0.
- **Commercial License**: For closed-source commercial use, private deployment, or consulting, please open a GitHub Issue to request a commercial license.
