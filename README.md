# bot-dashboard

<p align="center"><img src="docs/images/banner.svg" alt="bot-dashboard: see which of your Discord bots is down, and why." width="100%"></p>

<p align="center">
  <a href="https://discord.gg/UNJMurVbty"><img src="https://img.shields.io/badge/Discord-Join%20us-5865F2?style=for-the-badge&logo=discord&logoColor=white" alt="Join our Discord"></a>
  <img src="https://img.shields.io/badge/Python-3-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Needs Python 3">
  <img src="https://img.shields.io/badge/Linux-systemd-E6A23C?style=for-the-badge&logo=linux&logoColor=white" alt="Needs Linux with systemd">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-5cc8a1?style=for-the-badge" alt="MIT licence"></a>
</p>

<p align="center"><a href="#start">Start</a> · <a href="#keys">Keys</a> · <a href="https://discord.gg/UNJMurVbty">Discord</a></p>

**See at a glance which of your Discord bots is down, and why.**

A terminal dashboard for bots that run as systemd user services. One Python file, nothing to install.

- **Health first:** the header counts problems, and Tab jumps to the next one.
- **The reason, not just "failed":** exit codes, restarts and failures are shown in words, readable without colour.
- **Logs beside it:** follow the selected bot's log or show only its errors.
- **Safe actions:** restarting or stopping asks first.

<p align="center"><img src="docs/images/dashboard.svg" alt="The dashboard with four made-up bots: Quiz bot has failed with oom-kill, and its log shows it ran out of memory" width="90%"></p>

The bots in this picture are made up.

## Start

You need Linux with systemd and Python 3.

```sh
git clone https://github.com/nyaggasoftware/bot-dashboard
cd bot-dashboard
python3 bots.py
```

List your own services in `UNITS` near the top of `bots.py`:

```python
{'unit': 'my-bot', 'name': 'My bot', 'log': '~/my-bot.log'},
```

`unit` is the systemd user service and `log` is the file to follow.

## Keys

| Key | Action |
|---|---|
| ↑ ↓ or `k` `j` | select a bot |
| Tab | next bot with a problem |
| `r` | restart |
| `s` | start or stop |
| `e` | errors only, or the whole log |
| `l` | open the log full screen |
| `q` | quit |

## Development

```sh
python3 -m unittest
```

[MIT licence](LICENSE)
