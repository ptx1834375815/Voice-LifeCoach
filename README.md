# Digital Secretary / 数字秘书 (`Voice-LifeCoach`)

[![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-142B44.svg)](LICENSE)
[![Privacy: Local-First](https://img.shields.io/badge/Privacy-100%25_Local--First-1E4E79.svg)]()
[![Mode: Need-Aware](https://img.shields.io/badge/Coaching-Need--Aware_Proactive-2F3E4E.svg)]()

**English** | [中文文档](#中文文档)

![Overview Architecture](assets/overview.png)

> **Your 24/7 Local AI Chief of Staff: Continuous Voice Capture → Personal Life History → Need-Aware Proactive Action Guidance.**

Great ideas vanish in 5 minutes, and daily plans drift by noon. **Digital Secretary** runs silently on your phone and local machine: it continuously records your spoken thoughts, transcribes them into a searchable personal `History`, and **stays silently in the background and **proactively messages you only when it detects you are stuck, drifting, or truly need guidance** on what to do next.

### Why Digital Secretary? (Before vs After)

| Dimension | Traditional Note-Taking / Todo Apps | Digital Secretary (`Voice-LifeCoach`) |
|---|---|---|
| **Capture Friction** | Must stop, unlock phone, type manually | **Zero-friction always-on mobile voice** (`android/`) |
| **Memory Continuity** | Fragmented notes nobody ever re-reads | **Continuous local `History` timeline** (`lifecoach/pipeline.py`) |
| **Execution Coaching** | Passive lists; easy to procrastinate | **Need-aware proactive nudges (silent when focused)** (`advisor.py` + `push.py`) |
| **Data Privacy** | Uploaded to third-party SaaS clouds | **100% local server & storage**, zero personal audio leaked |

### Repository Structure
```text
Voice-LifeCoach/
├── android/         # Termux/Android always-on recording & silent upload scripts
├── lifecoach/       # Local HTTP receiver, ASR transcriber, supervisor, 30-min advisor & Feishu push
├── tests/           # Offline E2E & ASR comparison scripts
├── start.sh         # One-command daemon startup
└── .env.example     # Local port & LLM endpoint configuration template
```

---

## 中文文档

> **24 小时随身 AI 数字秘书：实时录音 → 沉淀连续个人 History → 静默守护，判断你需要帮助时主动推送“下一步该做什么”**

科研与高强度工作中最宝贵的灵感往往转瞬即逝，而一天的计划常常在不知不觉中偏航。**数字秘书（Voice-LifeCoach）** 是一套全本地、隐私可控的随身协同系统：
1. **无感实时采集（`android/`）**：手机后台持续分段录音，静默上传至你自己的本地服务器；
2. **个人 History 沉淀（`lifecoach/`）**：本地守护进程自动语音转写、去噪归档，形成完整的个人数字时间线；
3. **按需主动介入指导（`advisor.py` + `push.py`）**：平时静默陪伴不打扰；一旦从实时语音与上下文中判断你遇到卡壳、纠结、偏航或需要提醒时，立即向手机/飞书推送一条精炼、可执行的“下一步行动建议”。

---

## Ecosystem / 配套开源生态

| Repository | Role | Positioning |
|---|---|---|
| **[Research-Agent-Hub](https://github.com/ptx1834375815/Research-Agent-Hub)** | Multi-Agent Research OS | 4-layer LLM orchestrator (`tmux` + `aoe` + Feishu + Failover) |
| **[Voice-LifeCoach](https://github.com/ptx1834375815/Voice-LifeCoach)** | Digital Secretary (数字秘书) | 24/7 voice capture → personal `History` → 30-min proactive coaching |
| **[Geo-Academic-Toolbox](https://github.com/ptx1834375815/Geo-Academic-Toolbox)** | Publishing Pipeline | Single-source `LaTeX/Markdown → Double-Spaced DOCX & PDF` |

## License & Commercial Use / 开源协议与商业授权

- **Open Source (`AGPL-3.0-only`)**: Free for academic, personal, and open-source use. Any modified version or network service deployment must also be open-sourced under AGPL-3.0.
- **Commercial License**: For closed-source commercial use, private deployment, or enterprise consulting, please open a GitHub Issue to request a commercial license.
