# bot-dashboard

**See at a glance which of your Discord bots is down, and why.**

A terminal dashboard for bots that run as systemd user services. One Python file, nothing to install.

- **Health first:** the header counts problems, and Tab jumps to the next one.
- **The reason, not just "failed":** exit codes, restarts and failures are shown in words, readable without colour.
- **Logs beside it:** follow the selected bot's log or show only its errors.
- **Safe actions:** restarting or stopping asks first.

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
