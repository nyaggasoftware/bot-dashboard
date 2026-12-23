#!/usr/bin/env python3
"""bots.py — curses dashboard for Discord bots running as systemd --user services."""

import curses
import errno
import json
import os
import re
import select
import subprocess
import sys
import time

# Edit this list to configure your units.
AI_KEYS = ('wynn', 'pm:ask', 'wynn-fu-modal')
def usage_line(path='~/projects/wynnseek-bot/usage.json', day=None):
    """Today's Wynnyagga AI use: total interactions and AI questions."""
    day = day or time.strftime('%Y-%m-%d', time.gmtime())  # bot keys days in UTC
    try:
        with open(os.path.expanduser(path)) as f:
            u = json.load(f).get(day, {})
    except (OSError, ValueError):
        return None
    ai = sum(v for k, v in u.items() if k in AI_KEYS)
    top = sorted(((v, k) for k, v in u.items() if k not in AI_KEYS), reverse=True)[:3]
    tail = ' · top: ' + ', '.join(f'{k} {v}' for v, k in top) if top else ''
    return f'Wynnyagga AI today: {sum(u.values())} uses, {ai} AI questions{tail}'

def snapshot_line(path='~/projects/wynnseek-bot/snapshots', now=None):
    """Age of the Wynnyagga snapshot jobs (territory hourly, members 6-hourly); a stalled job shows up here."""
    d = os.path.expanduser(path); now = now or time.time()
    try:
        files = os.listdir(d)
    except OSError:
        return None
    def age(prefix, every_h):
        ts = [os.path.getmtime(os.path.join(d, f)) for f in files if f.startswith(prefix)]
        if not ts: return 'none'
        m = int((now - max(ts)) // 60)
        late = ' (overdue)' if m >= 2 * every_h * 60 else ''  # one late run is tolerated
        return (f'{m}m ago' if m < 120 else f'{m // 60}h ago') + late
    return f'Snapshots: territory {age("terr-", 1)} · members {age("members-", 6)}'

UNITS = [
    {'unit': 'my-bot', 'name': 'My bot', 'log': '~/my-bot.log'},
    {'unit': 'my-other-bot', 'name': 'My other bot', 'log': '~/my-other-bot.log'},
]

REFRESH = 2.0
SHOW_PROPS = ('ActiveState', 'SubState', 'ActiveEnterTimestampMonotonic',
              'MainPID', 'MemoryCurrent', 'NRestarts', 'Result')
TAIL_BYTES = 64 * 1024
SECOND = 1_000_000  # systemd monotonic timestamps are microseconds
RECENT_RESTART = 300  # seconds up before an auto-restarted bot counts as ok


# ---------------------------------------------------------------------------
# Pure helpers (no curses)
# ---------------------------------------------------------------------------

def clean(s):
    """Strip control characters (except tab/newline kept as spaces)."""
    return ''.join(ch for ch in s if ch == '\t' or ch >= ' ').replace('\t', ' ')


def parse_show(text):
    """Parse `systemctl show` KEY=VALUE lines into a dict."""
    out = {}
    for line in text.splitlines():
        if '=' in line:
            k, _, v = line.partition('=')
            out[k.strip()] = v.strip()
    return out


def fmt_uptime(seconds):
    """Format seconds as '45s', '2h 05m', '3d 4h'."""
    if seconds is None:
        return '?'
    if seconds < 0:
        seconds = 0
    s = int(seconds)
    if s < 60:
        return f'{s}s'
    if s < 3600:
        return f'{s // 60}m'
    if s < 86400:
        h, m = divmod(s // 60, 60)
        return f'{h}h {m:02d}m'
    d, h = divmod(s // 3600, 24)
    return f'{d}d {h}h'


def fmt_mem(value_str):
    """Format MemoryCurrent bytes as '37 MB' or '-' if unset/invalid."""
    if not value_str or value_str in ('[not set]', '18446744073709551615'):
        return '-'
    try:
        n = int(value_str)
    except ValueError:
        return '-'
    if n < 0 or n == 18446744073709551615:
        return '-'
    if n < 1024 * 1024:
        return f'{max(1, round(n / 1024))} KB'
    if n < 1024 * 1024 * 1024:
        return f'{round(n / (1024 * 1024))} MB'
    return f'{n / (1024 * 1024 * 1024):.1f} GB'


def dot_state(active, sub):
    """Return 'ok', 'warn', or 'bad' for a (active, sub) state pair."""
    a = (active or '').lower()
    s = (sub or '').lower()
    if a == 'active' and s in ('running', 'waiting', 'exited'):
        return 'ok'
    if a in ('activating', 'reloading', 'deactivating'):
        return 'warn'
    return 'bad'


def is_streaming(path, now=None):
    """True if path exists and its mtime is < 30 s ago."""
    p = os.path.expanduser(path)
    if now is None:
        now = time.time()
    try:
        st = os.stat(p)
    except OSError:
        return False
    return (now - st.st_mtime) < 30


def read_tail(path, n):
    """Return (last n lines, whether a partial line was dropped). Raises OSError."""
    p = os.path.expanduser(path)
    start = max(0, os.path.getsize(p) - TAIL_BYTES)
    with open(p, 'rb') as f:
        f.seek(start)
        data = f.read()
    lines = data.decode('utf-8', errors='replace').splitlines()
    dropped = start > 0 and bool(lines)
    if dropped:
        lines = lines[1:]  # first line is likely partial
    return (lines[-n:] if n > 0 else []), dropped


def tail_lines(path, n):
    """Return last n lines of file, reading at most the last 64 KB."""
    try:
        return read_tail(path, n)[0]
    except OSError:
        return []


def log_lines(path, n):
    """Return the log tail, or one line explaining why there is nothing to show."""
    try:
        lines, dropped = read_tail(path, n)
    except OSError as e:
        return [f'Cannot read this log: {e.strerror or e}. Log paths are set in UNITS in bots.py.']
    if lines:
        return lines
    if dropped:
        return ['The last 64 KB of this log is one very long line, so it is not shown.']
    return ['This log is readable but has no lines to show yet.']


def run_cmd(args, timeout=5):
    """Run command, return (ok, stdout, stderr). Never raises."""
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return (r.returncode == 0, r.stdout, r.stderr)
    except subprocess.TimeoutExpired:
        return (False, '', 'timeout')
    except Exception as e:
        return (False, '', str(e))


def fetch_state(unit):
    """Fetch systemctl show props for a unit; return dict (possibly empty)."""
    ok, out, err = run_cmd(['systemctl', '--user', 'show', unit,
                            '-p', ','.join(SHOW_PROPS)], timeout=5)
    if not ok:
        return {}
    return parse_show(out)


def guard_busy(u, now=None):
    """Return the busy badge text if the guard is active, else None."""
    kind = u.get('busy')
    if not kind:
        return None
    if kind == 'stream':
        path = '~/stream-bot/resume.json'
        if is_streaming(path, now):
            return 'streaming'
        return None
    if kind == 'wynn':
        ok, out, _ = run_cmd(['pgrep', '-f', r'^python3 .*app/wynnseek\.py'],
                             timeout=5)
        if ok and out.strip():
            return 'answering'
        return None
    return None


# ---------------------------------------------------------------------------
# Curses UI
# ---------------------------------------------------------------------------

def init_colors():
    """Return dict of color pairs, or empty dict if no colors."""
    if not curses.has_colors():
        return {}
    curses.start_color()
    try:
        curses.use_default_colors()
    except curses.error:
        pass
    pairs = {
        'header': (1, curses.COLOR_GREEN, -1, curses.A_BOLD),
        'ok':     (2, curses.COLOR_GREEN, -1, 0),
        'warn':   (3, curses.COLOR_YELLOW, -1, 0),
        'bad':    (4, curses.COLOR_RED, -1, 0),
        'dim':    (5, -1, -1, curses.A_DIM),
        'error':  (6, curses.COLOR_RED, -1, 0),
        'warnln': (7, curses.COLOR_YELLOW, -1, 0),
        'box':    (8, curses.COLOR_CYAN, -1, 0),
    }
    result = {}
    for name, (idx, fg, bg, attr) in pairs.items():
        try:
            curses.init_pair(idx, fg, bg)
            result[name] = curses.color_pair(idx) | attr
        except curses.error:
            result[name] = attr
    return result


def addstr_safe(win, y, x, text, attr=0):
    """Write text at (y, x), clipped to window, ignoring errors."""
    maxy, maxx = win.getmaxyx()
    if y < 0 or y >= maxy or x >= maxx:
        return
    if x < 0:
        text = text[-x:]
        x = 0
    avail = maxx - x
    if avail <= 0:
        return
    try:
        win.addstr(y, x, text[:avail - 1] if y == maxy - 1 else text[:avail], attr)
    except curses.error:
        pass


def truncate(s, width):
    """Truncate string to width chars."""
    if width <= 0:
        return ''
    return s[:width]


def headline(rows):
    """Summarise row health, naming the first unit whose dot is not green."""
    check = [r['name'] for r in rows if r['dstate'] != 'ok']
    text = f'{len(rows) - len(check)}/{len(rows)} ok'
    if check:
        text += f' · check {check[0]}'
        if len(check) > 1:
            text += f' +{len(check) - 1} more'
    return text


def next_problem(rows, sel):
    """Return the next row after sel (wrapping) whose dot is not green, or None."""
    for step in range(1, len(rows) + 1):
        i = (sel + step) % len(rows)
        if rows[i]['dstate'] != 'ok':
            return i
    return None


def draw_header(stdscr, colors, now_str, summary):
    h, w = stdscr.getmaxyx()
    stdscr.erase()
    attr = colors.get('header', curses.A_BOLD)
    right = now_str + ' '
    left = truncate(f' ⚔ BOTS · {summary}', w - len(right) - 1)
    addstr_safe(stdscr, 0, 0, left, attr)
    addstr_safe(stdscr, 0, max(0, w - len(right)), right, attr)


def build_row(idx, u, state, uptime_s, mem, restarts, busy, selected):
    active = state.get('ActiveState', '?') if state else '?'
    sub = state.get('SubState', '') if state else ''
    dstate = dot_state(active, sub)
    detail = sub
    # a crash-looping bot is "active (running)" between crashes
    if dstate == 'ok' and restarts and uptime_s is not None and uptime_s < RECENT_RESTART:
        dstate, detail = 'warn', 'restarted'
    # a different shape per state, so health is readable without colour
    dot_char = {'ok': '●', 'warn': '!', 'bad': 'X'}[dstate]
    if active == 'failed' and state.get('Result') not in (None, '', 'success'):
        detail = state['Result']  # why it failed, e.g. oom-kill, as `systemctl status` shows
    state_str = f'{active} ({detail})' if active != '?' else '?'
    # systemd keeps the last ActiveEnter timestamp after a unit goes down
    down = active in ('inactive', 'failed', 'activating', 'deactivating')
    up = '-' if down else fmt_uptime(uptime_s)
    memv = fmt_mem(mem)
    rst = restarts if restarts is not None else '?'
    return {
        'selected': selected,
        'dot': dot_char,
        'dstate': dstate,
        'name': u['name'],
        'state': state_str,
        'uptime': up,
        'mem': memv,
        'restarts': str(rst),
        'busy': busy or '',
    }


# drawn as a table row, so headings always line up with the values
HEADINGS = {'selected': False, 'dot': ' ', 'dstate': 'ok', 'name': 'NAME', 'state': 'STATE',
            'uptime': 'UPTIME', 'mem': 'MEMORY', 'restarts': 'RESTARTS', 'busy': ''}


def draw_table(stdscr, colors, rows, top):
    """Draw the table rows starting at line top. Returns y after last row."""
    h, w = stdscr.getmaxyx()
    y = top
    # column widths: marker(2) dot(2) name(20) state(24) uptime(10) mem(10) restarts(8) busy(rest)
    c_marker = 2
    c_dot = 2
    c_name = min(20, max(8, w // 5))
    c_state = min(24, max(10, w // 4))
    c_up = 9
    c_mem = 9
    c_rst = 4
    busy_w = w - (c_marker + c_dot + c_name + 1 + c_state + 1 +
                  c_up + 1 + c_mem + 1 + c_rst + 1) - 1
    busy_w = max(0, busy_w)
    for r in rows:
        if y >= h - 2:
            break
        x = 0
        marker = '▶ ' if r['selected'] else '  '
        addstr_safe(stdscr, y, x, marker, colors.get('header', 0) if r['selected'] else 0)
        x += c_marker
        dat = colors.get(r['dstate'], 0)
        addstr_safe(stdscr, y, x, r['dot'], dat)
        x += c_dot
        addstr_safe(stdscr, y, x, truncate(r['name'], c_name).ljust(c_name),
                     curses.A_BOLD if r['selected'] else 0)
        x += c_name + 1
        addstr_safe(stdscr, y, x, truncate(r['state'], c_state).ljust(c_state))
        x += c_state + 1
        addstr_safe(stdscr, y, x, r['uptime'].ljust(c_up))
        x += c_up + 1
        addstr_safe(stdscr, y, x, r['mem'].ljust(c_mem), curses.A_DIM)
        x += c_mem + 1
        addstr_safe(stdscr, y, x, r['restarts'].ljust(c_rst), curses.A_DIM)
        x += c_rst + 1
        if busy_w > 0 and r['busy']:
            addstr_safe(stdscr, y, x, truncate(r['busy'], busy_w), curses.A_DIM)
        y += 1
    return y


def is_error(line):
    """True if a log line mentions an error or failure."""
    low = line.lower()
    return 'error' in low or 'failed' in low


def hidden_errors(hidden):
    """Describe error lines loaded but scrolled out of the pane, or ''."""
    n = sum(is_error(clean(ln)) for ln in hidden)
    return f' ↑ error/failed on {n} of the {len(hidden)} lines above ' if n else ''


def only_errors(lines):
    """Return (error lines, ''), or (lines, a note) when none match."""
    errors = [ln for ln in lines if is_error(clean(ln))]
    return (errors, '') if errors else (lines, ' No matching errors in loaded lines ')


def draw_log_pane(stdscr, colors, top, bottom, log_path, lines, note=''):
    """Draw boxed log pane between rows top and bottom (inclusive).

    A note replaces the hidden-error count on the bottom border.
    """
    h, w = stdscr.getmaxyx()
    if bottom - top < 3:
        return
    attr = colors.get('box', curses.A_DIM)
    title = f' {clean(os.path.expanduser(log_path))} '
    title = truncate(title, max(0, w - 4))
    # top border
    addstr_safe(stdscr, top, 0, '┌' + '─' * max(0, w - 2) + '┐', attr)
    addstr_safe(stdscr, top, 2, title, attr)
    # bottom border
    addstr_safe(stdscr, bottom, 0, '└' + '─' * max(0, w - 2) + '┘', attr)
    inner_h = bottom - top - 1
    if inner_h <= 0:
        return
    inner_w = max(0, w - 4)
    visible = lines[-inner_h:] if inner_h > 0 else []
    addstr_safe(stdscr, bottom, 2, truncate(note or hidden_errors(lines[:-inner_h]), inner_w),
                attr if note else colors.get('error', 0))
    pad = inner_h - len(visible)
    y = top + 1
    for i in range(pad):
        addstr_safe(stdscr, y + i, 0, '│', attr)
        addstr_safe(stdscr, y + i, w - 1, '│', attr)
    for ln in visible:
        s = clean(ln)
        if is_error(s):
            lattr = colors.get('error', 0)
        elif 'warn' in s.lower():
            lattr = colors.get('warnln', 0)
        else:
            lattr = 0
        addstr_safe(stdscr, y, 0, '│', attr)
        addstr_safe(stdscr, y, 2, truncate(s, inner_w), lattr)
        addstr_safe(stdscr, y, w - 1, '│', attr)
        y += 1


def draw_footer(stdscr, colors, text):
    h, w = stdscr.getmaxyx()
    attr = colors.get('dim', curses.A_DIM)
    addstr_safe(stdscr, h - 1, 0, truncate(' ' + text, w - 1), attr)


def suspend_for_pager(stdscr, path):
    """Suspend curses and open log in less (or $PAGER)."""
    p = os.path.expanduser(path)
    pager = os.environ.get('PAGER') or 'less'
    if pager == 'less' or pager.endswith('/less'):
        cmd = [pager, '+G', p]
    else:
        cmd = pager.split() + [p]
    curses.def_prog_mode()
    curses.endwin()
    try:
        subprocess.run(cmd)
    except Exception:
        pass
    try:
        stdscr.refresh()
        curses.reset_prog_mode()
    except curses.error:
        pass


def main(stdscr):
    curses.curs_set(0)
    stdscr.nodelay(True)
    stdscr.keypad(True)
    colors = init_colors()

    sel = 0
    states = {}
    uptimes = {}
    busies = {}
    log_cache = {}
    info_lines = ()
    last_refresh = 0.0
    footer_msg = ''
    footer_until = 0.0
    prompt = None  # (text, action_kind, unit_index)
    errors_only = False  # kept while moving between bots
    busy_since = time.monotonic()

    def refresh():
        nonlocal last_refresh, states, uptimes, busies, log_cache, info_lines
        now = time.time()
        # read here, not per frame: the main loop redraws about 20 times a second
        info_lines = (usage_line(), snapshot_line())
        for i, u in enumerate(UNITS):
            st = fetch_state(u['unit'])
            states[i] = st
            mono = st.get('ActiveEnterTimestampMonotonic', '')
            try:
                monon = int(mono)
            except ValueError:
                monon = 0
            if monon > 0:
                uptimes[i] = max(0, (time.monotonic() * SECOND - monon) / SECOND)
            else:
                uptimes[i] = None
            try:
                busies[i] = guard_busy(u, now)
            except Exception:
                busies[i] = None
        log_cache = {}
        last_refresh = time.monotonic()

    def log_for(i):
        if i in log_cache:
            return log_cache[i]
        try:
            n = 200
            lines = log_lines(UNITS[i]['log'], n)
        except Exception:
            lines = []
        log_cache[i] = lines
        return lines

    def set_footer(msg, secs=3.0):
        nonlocal footer_msg, footer_until
        footer_msg = msg
        footer_until = time.monotonic() + secs

    def do_action(kind, i):
        u = UNITS[i]
        verb = {'restart': 'Restart', 'start': 'Start', 'stop': 'Stop'}[kind]
        ok, out, err = run_cmd(['systemctl', '--user', kind, u['unit']])
        if ok:
            set_footer(f'{verb}: {u["name"]} — ok')
        else:
            msg = clean(err.strip().splitlines()[-1]) if err.strip() else 'failed'
            set_footer(f'{verb} {u["name"]}: {msg}', 5.0)
        refresh()

    def confirm_prompt(kind, i):
        u = UNITS[i]
        verb = {'restart': 'Restart', 'start': 'Start', 'stop': 'Stop'}[kind]
        busy = busies.get(i)
        if busy:
            return f'{u["name"]} is {busy} right now. {verb} anyway? y/N'
        return f'{verb} {u["name"]}? y/N'

    refresh()

    while True:
        try:
            stdscr.erase()
        except curses.error:
            pass

        now = time.monotonic()
        if now - last_refresh >= REFRESH:
            refresh()

        h, w = stdscr.getmaxyx()
        clock = time.strftime('%H:%M:%S')

        rows = []
        for i, u in enumerate(UNITS):
            st = states.get(i, {})
            rst = st.get('NRestarts')
            try:
                rst = int(rst) if rst is not None else None
            except ValueError:
                rst = None
            rows.append(build_row(i, u, st, uptimes.get(i), st.get('MemoryCurrent'),
                                  rst, busies.get(i), i == sel))

        draw_header(stdscr, colors, clock, headline(rows))
        table_top = 2
        draw_table(stdscr, colors, [HEADINGS], table_top - 1)
        y_after = draw_table(stdscr, colors, rows, table_top)
        for ul in info_lines:
            if ul and y_after < h - 2:
                try:
                    stdscr.addnstr(y_after, 2, ul, max(0, w - 4))
                except curses.error:
                    pass
                y_after += 1

        footer_y = h - 1
        log_top = y_after + 1
        log_bottom = footer_y - 1
        if log_bottom - log_top >= 3:
            u = UNITS[sel]
            try:
                lines = log_for(sel)
            except Exception:
                lines = []
            note = ''
            if errors_only:
                lines, note = only_errors(lines)
            draw_log_pane(stdscr, colors, log_top, log_bottom, u['log'], lines, note)

        if prompt:
            draw_footer(stdscr, colors, prompt[0])
        elif footer_msg and time.monotonic() < footer_until:
            draw_footer(stdscr, colors, footer_msg)
        else:
            draw_footer(stdscr, colors,
                        '↑↓ select  Tab next problem  r restart  s start/stop  l log  '
                        f'e {"all log" if errors_only else "errors"}  q quit')

        try:
            stdscr.refresh()
        except curses.error:
            pass

        # Input
        try:
            ch = stdscr.getch()
        except curses.error:
            ch = -1

        if ch == -1:
            time.sleep(0.05)
            continue

        if prompt is not None:
            if ch in (ord('y'), ord('Y')):
                kind, i = prompt[1], prompt[2]
                prompt = None
                do_action(kind, i)
            elif ch in (ord('n'), ord('N'), 27):
                prompt = None
            continue

        if ch in (ord('q'), 27):
            return
        if ch in (curses.KEY_UP, ord('k')):
            sel = (sel - 1) % len(UNITS)
        elif ch in (curses.KEY_DOWN, ord('j')):
            sel = (sel + 1) % len(UNITS)
        elif ch == ord('\t'):
            target = next_problem(rows, sel)
            if target is None:
                set_footer('No problems to jump to')
            else:
                sel = target
        elif ch == ord('r'):
            prompt = (confirm_prompt('restart', sel), 'restart', sel)
        elif ch == ord('s'):
            st = states.get(sel, {})
            active = st.get('ActiveState', '')
            if active == 'active':
                prompt = (confirm_prompt('stop', sel), 'stop', sel)
            else:
                prompt = (confirm_prompt('start', sel), 'start', sel)
        elif ch == ord('e'):
            errors_only = not errors_only
        elif ch == ord('l'):
            suspend_for_pager(stdscr, UNITS[sel]['log'])
            log_cache.pop(sel, None)
            try:
                stdscr.nodelay(True)
                stdscr.keypad(True)
                curses.curs_set(0)
            except curses.error:
                pass


def run():
    try:
        curses.wrapper(main)
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    run()
