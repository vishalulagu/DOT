---
name: daily-briefing
description: Summarize system health, saved notes, and pending reminders in a crisp briefing.
triggers: daily briefing, morning briefing, status summary, briefing kudu
enabled: true
---
When the user asks for a daily briefing or status summary:
1. Check `system_info` for CPU, memory, disk, and battery state.
2. Check `notes` for recent saved notes (note that `notes` displays locally).
3. Present a short, structured summary in the user's language (English, Tanglish, or Tamil) with actionable highlights only.
