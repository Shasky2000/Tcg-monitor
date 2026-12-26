# TCG monitor

Draait via GitHub Actions (`.github/workflows/monitor.yml`), ongeveer elke 5 minuten.
`monitor.py` pingt nieuwe kaarten, `steal_ping.py` pingt steals in Discord.

Nodig onder Settings > Secrets and variables > Actions:
- `DISCORD_WEBHOOK_URL`
- `DISCORD_USER_ID` (optioneel)

Zonder webhook draait alleen een test die niets verstuurt.
