import errno
import os
import tempfile
import time
import unittest
from unittest import mock

import bots


class TestHelpers(unittest.TestCase):
    def test_parse_show(self):
        text = (
            "ActiveState=active\n"
            "SubState=running\n"
            "MainPID=1234\n"
            "MemoryCurrent=[not set]\n"
            "NRestarts=0\n"
        )
        d = bots.parse_show(text)
        self.assertEqual(d['ActiveState'], 'active')
        self.assertEqual(d['SubState'], 'running')
        self.assertEqual(d['MemoryCurrent'], '[not set]')

    def test_parse_show_empty(self):
        self.assertEqual(bots.parse_show(''), {})

    def test_fmt_uptime(self):
        self.assertEqual(bots.fmt_uptime(45), '45s')
        self.assertEqual(bots.fmt_uptime(0), '0s')
        self.assertEqual(bots.fmt_uptime(125), '2m')
        self.assertEqual(bots.fmt_uptime(2 * 3600 + 5 * 60), '2h 05m')
        self.assertEqual(bots.fmt_uptime(3 * 86400 + 4 * 3600), '3d 4h')
        self.assertEqual(bots.fmt_uptime(None), '?')

    def test_fmt_mem(self):
        self.assertEqual(bots.fmt_mem('[not set]'), '-')
        self.assertEqual(bots.fmt_mem(''), '-')
        self.assertEqual(bots.fmt_mem('garbage'), '-')
        self.assertEqual(bots.fmt_mem(str(37 * 1024 * 1024)), '37 MB')
        self.assertEqual(bots.fmt_mem('18446744073709551615'), '-')
        self.assertEqual(bots.fmt_mem(str(512 * 1024)), '512 KB')

    def test_clean(self):
        s = 'hello\x00\x01\x07world\n'
        self.assertEqual(bots.clean(s), 'helloworld')

    def test_dot_state(self):
        self.assertEqual(bots.dot_state('active', 'running'), 'ok')
        self.assertEqual(bots.dot_state('active', 'waiting'), 'ok')
        self.assertEqual(bots.dot_state('activating', 'start'), 'warn')
        self.assertEqual(bots.dot_state('reloading', 'reload'), 'warn')
        self.assertEqual(bots.dot_state('failed', 'failed'), 'bad')
        self.assertEqual(bots.dot_state('inactive', 'dead'), 'bad')

    def test_build_row_uptime_only_while_up(self):
        def uptime(active):
            return bots.build_row(0, {'name': 'Bot'}, {'ActiveState': active},
                                  7500, None, 0, None, False)['uptime']
        for active in ('active', 'reloading'):
            self.assertEqual(uptime(active), '2h 05m')
        for active in ('inactive', 'failed', 'activating', 'deactivating'):
            self.assertEqual(uptime(active), '-')
        self.assertEqual(
            bots.build_row(0, {'name': 'Bot'}, {}, None, None, None,
                           None, False)['uptime'], '?')

    def test_is_streaming(self):
        with tempfile.NamedTemporaryFile(delete=False) as f:
            p = f.name
            f.write(b'{}')
        try:
            now = os.path.getmtime(p) + 5
            self.assertTrue(bots.is_streaming(p, now))
            now2 = os.path.getmtime(p) + 60
            self.assertFalse(bots.is_streaming(p, now2))
            self.assertFalse(bots.is_streaming('/nonexistent/path', now))
        finally:
            os.unlink(p)

    def test_tail_lines_large_file(self):
        with tempfile.NamedTemporaryFile('w', delete=False) as f:
            p = f.name
            # Write more than 64 KB
            for i in range(20000):
                f.write(f'line {i}\n')
            last_index = i
        try:
            lines = bots.tail_lines(p, 10)
            self.assertEqual(len(lines), 10)
            self.assertEqual(lines[-1].strip(), f'line {last_index}')
        finally:
            os.unlink(p)

    def test_tail_lines_missing(self):
        self.assertEqual(bots.tail_lines('/nonexistent/file', 5), [])

    def test_log_lines_explains_blank_pane(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'bot.log')
            missing = bots.log_lines(p, 5)
            self.assertEqual(len(missing), 1)
            self.assertIn(os.strerror(errno.ENOENT), missing[0])
            self.assertIn('UNITS', missing[0])

            open(p, 'w').close()
            self.assertEqual(bots.log_lines(p, 5),
                             ['This log is readable but has no lines to show yet.'])

            with open(p, 'w') as f:
                f.write('one\ntwo\n')
            self.assertEqual(bots.log_lines(p, 5), ['one', 'two'])

    def test_log_lines_reports_seek_and_read_errors(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'bot.log')
            open(p, 'w').close()
            for method in ('seek', 'read'):
                with self.subTest(method=method):
                    opener = mock.mock_open()
                    getattr(opener.return_value, method).side_effect = OSError(
                        errno.EIO, 'simulated failure')
                    with mock.patch('builtins.open', opener):
                        lines = bots.log_lines(p, 5)
                        self.assertEqual(bots.tail_lines(p, 5), [])
                    self.assertEqual(len(lines), 1)
                    self.assertIn('Cannot read this log: simulated failure', lines[0])

    def test_log_lines_explains_oversized_line(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'bot.log')
            for ending in ('', '\n'):
                with self.subTest(ending=ending):
                    with open(p, 'w') as f:
                        f.write('x' * (bots.TAIL_BYTES + 1) + ending)
                    self.assertEqual(
                        bots.log_lines(p, 5),
                        ['The last 64 KB of this log is one very long line, so it is not shown.'])


if __name__ == '__main__':
    unittest.main()


class TestUsage(unittest.TestCase):
    def test_usage_line(self):
        import json, tempfile
        with tempfile.NamedTemporaryFile('w', suffix='.json', delete=False) as f:
            json.dump({'2026-01-01': {'item': 3, 'wynn': 2, 'pm:ask': 1}}, f)
        self.assertEqual(bots.usage_line(f.name, '2026-01-01'), 'Wynnyagga AI today: 6 uses, 3 AI questions · top: item 3')
        self.assertEqual(bots.usage_line(f.name, '2026-01-02'), 'Wynnyagga AI today: 0 uses, 0 AI questions')
        self.assertIsNone(bots.usage_line('/nonexistent.json'))


class TestSnapshots(unittest.TestCase):
    def test_snapshot_line(self):
        import tempfile
        d = tempfile.mkdtemp()
        open(os.path.join(d, 'terr-2026-12-15.json'), 'w').close()
        now = os.path.getmtime(os.path.join(d, 'terr-2026-12-15.json')) + 5 * 3600
        self.assertEqual(bots.snapshot_line(d, now), 'Snapshots: territory 5h ago (overdue) · members none')
        self.assertIsNone(bots.snapshot_line('/nonexistent-dir'))

    def test_overdue_after_two_intervals_of_each_job(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ('terr-a.json', 'members-a.json'):
                p = os.path.join(d, name)
                open(p, 'w').close()
                os.utime(p, (1_000_000, 1_000_000))
            for minutes, expected in (
                    (119, 'territory 119m ago · members 119m ago'),
                    (120, 'territory 2h ago (overdue) · members 2h ago'),
                    (719, 'territory 11h ago (overdue) · members 11h ago'),
                    (720, 'territory 12h ago (overdue) · members 12h ago (overdue)')):
                with self.subTest(minutes=minutes):
                    line = bots.snapshot_line(d, 1_000_000 + minutes * 60)
                    self.assertEqual(line, 'Snapshots: ' + expected)
                    self.assertLessEqual(len(line), 76)  # main() clips to width - 4


class FakeWindow:
    def __init__(self, width):
        self.width = width
        self.line = [' '] * width

    def getmaxyx(self):
        return 24, self.width

    def erase(self):
        self.line = [' '] * self.width

    def addstr(self, y, x, text, attr=0):
        self.line[x:x + len(text)] = text


class TestHeadline(unittest.TestCase):
    def rows(self, *states):
        return [bots.build_row(i, {'name': f'Bot {i}'}, st, None, None, None, None, False)
                for i, st in enumerate(states)]

    def test_headline(self):
        up = {'ActiveState': 'active', 'SubState': 'running'}
        failed = {'ActiveState': 'failed', 'SubState': 'failed'}
        self.assertEqual(bots.headline(self.rows(up, up)), '2/2 ok')
        self.assertEqual(bots.headline(self.rows(up, failed)), '1/2 ok · check Bot 1')
        # An unreadable state must never count as healthy.
        self.assertEqual(bots.headline(self.rows(up, failed, {})),
                         '1/3 ok · check Bot 1 +1 more')

    def test_header_shows_summary_and_keeps_clock(self):
        for width in (80, 30):
            win = FakeWindow(width)
            bots.draw_header(win, {}, '12:34:56', '1/3 ok · check Bot 1 +1 more')
            line = ''.join(win.line)
            self.assertIn('1/3 ok', line)
            self.assertTrue(line.endswith(' 12:34:56 '))


class TestHealthMarker(unittest.TestCase):
    def test_health_is_readable_without_colour(self):
        for state, marker in (({'ActiveState': 'active', 'SubState': 'running'}, '●'),
                              ({'ActiveState': 'activating', 'SubState': 'start'}, '!'),
                              ({'ActiveState': 'failed', 'SubState': 'failed'}, 'X'),
                              ({}, 'X')):
            with self.subTest(state=state):
                win = FakeWindow(80)
                row = bots.build_row(0, {'name': 'Bot'}, state, None, None, None, None, False)
                bots.draw_table(win, {}, [row], 2)
                self.assertTrue(''.join(win.line).startswith(f'  {marker} Bot '))


class TestFailureReason(unittest.TestCase):
    def drawn_row(self, active, sub, result):
        """Draw one bot at 80 columns from scripted `systemctl show` output."""
        props = {'ActiveState': active, 'SubState': sub, 'Result': result}

        def systemctl(args, timeout=5):
            asked = args[args.index('-p') + 1].split(',')
            return True, ''.join(f'{k}={v}\n' for k, v in props.items() if k in asked), ''
        with mock.patch.object(bots, 'run_cmd', side_effect=systemctl):
            state = bots.fetch_state('bot')
        win = FakeWindow(80)
        row = bots.build_row(0, {'name': 'Bot'}, state, None, None, None, None, False)
        bots.draw_table(win, {}, [row], 2)
        return ''.join(win.line)

    def test_failed_bot_shows_why(self):
        for result in ('exit-code', 'oom-kill', 'core-dump'):
            with self.subTest(result=result):
                self.assertIn(f'failed ({result})', self.drawn_row('failed', 'failed', result))

    def test_state_is_unchanged_without_a_failure_reason(self):
        self.assertIn('failed (failed)', self.drawn_row('failed', 'failed', 'success'))
        self.assertIn('failed (failed)', self.drawn_row('failed', 'failed', ''))
        self.assertIn('active (running)', self.drawn_row('active', 'running', 'success'))
        self.assertIn('inactive (dead)', self.drawn_row('inactive', 'dead', 'exit-code'))


class TestRecentRestart(unittest.TestCase):
    def row(self, uptime_s, restarts, active='active', sub='running'):
        return bots.build_row(0, {'name': 'Bot'}, {'ActiveState': active, 'SubState': sub},
                              uptime_s, None, restarts, None, False)

    def test_auto_restarted_bot_is_a_problem_until_it_stays_up(self):
        row = self.row(5, 57)
        self.assertEqual(bots.headline([row]), '0/1 ok · check Bot')
        self.assertEqual(bots.next_problem([row], 0), 0)
        win = FakeWindow(80)
        bots.draw_table(win, {}, [row], 2)
        line = ''.join(win.line)
        self.assertTrue(line.startswith('  ! Bot '))
        self.assertIn('active (restarted)', line)

    def test_other_bots_are_unchanged(self):
        # Stable since its last crash, never auto-restarted, a timer, unknown uptime.
        for uptime_s, restarts in ((bots.RECENT_RESTART, 57), (5, 0), (5, None), (None, 57)):
            with self.subTest(uptime_s=uptime_s, restarts=restarts):
                row = self.row(uptime_s, restarts)
                self.assertEqual((row['dstate'], row['state']), ('ok', 'active (running)'))
        self.assertEqual(self.row(5, 57, 'failed', 'failed')['dstate'], 'bad')


class TestNextProblem(unittest.TestCase):
    def test_cycles_through_problems_only(self):
        rows = [{'dstate': s} for s in ('ok', 'bad', 'ok', 'warn')]
        self.assertEqual([bots.next_problem(rows, i) for i in range(4)], [1, 3, 3, 1])
        self.assertEqual(bots.next_problem(rows[:2], 1), 1)
        self.assertIsNone(bots.next_problem(rows[:1], 0))

    def footers(self, states, keys, log=()):
        """Run the dashboard with scripted keys; return the footers it drew."""
        win = mock.Mock()
        win.getmaxyx.return_value = (24, 80)
        win.getch.side_effect = [ord(k) for k in keys]
        units = [{'unit': name, 'name': name, 'log': 'x.log'} for name in states]
        with mock.patch.object(bots, 'UNITS', units), \
                mock.patch.object(bots.curses, 'curs_set'), \
                mock.patch.object(bots, 'init_colors', return_value={}), \
                mock.patch.object(bots, 'fetch_state', side_effect=lambda n: {
                    'ActiveState': states[n], 'SubState': 'running'}), \
                mock.patch.object(bots, 'log_lines', return_value=list(log)), \
                mock.patch.object(bots, 'usage_line', return_value=None), \
                mock.patch.object(bots, 'snapshot_line', return_value=None), \
                mock.patch.object(bots, 'draw_footer') as footer:
            bots.main(win)
        return [call.args[2] for call in footer.call_args_list]

    def test_tab_selects_the_problem_in_one_key(self):
        drawn = self.footers({'A': 'active', 'B': 'active', 'C': 'failed'}, '\trnq')
        self.assertIn('Tab next problem', drawn[0])
        self.assertIn('Restart C? y/N', drawn)

    def test_tab_says_when_there_is_no_problem(self):
        drawn = self.footers({'A': 'active', 'B': 'active'}, '\tq')
        self.assertEqual(drawn[1], 'No problems to jump to')

    def test_e_filters_every_bot_log_until_pressed_again(self):
        log = ['ERROR one', 'fine', 'login failed']
        with mock.patch.object(bots, 'draw_log_pane') as pane:
            drawn = self.footers({'A': 'active', 'B': 'failed'}, 'e\teq', log)
        errors = ['ERROR one', 'login failed']
        self.assertEqual([call.args[5] for call in pane.call_args_list],
                         [log, errors, errors, log])
        self.assertIn('e errors', drawn[0])
        self.assertIn('e all log', drawn[1])
        for text in drawn:
            # An 80-column footer has a leading space and an unused last cell.
            self.assertLessEqual(len(text), 78)

    def test_error_filter_keeps_lines_when_none_match(self):
        lines = ['Cannot read this log: Permission denied']
        with mock.patch.object(bots, 'draw_log_pane') as pane:
            self.footers({'A': 'active'}, 'eq', lines)
        self.assertEqual([call.args[5:] for call in pane.call_args_list],
                         [(lines, ''), (lines, ' No matching errors in loaded lines ')])


class TestIdleWork(unittest.TestCase):
    def test_idle_frames_do_not_reread_usage_and_snapshots(self):
        """Five idle seconds: 101 frames, but one read per 2 s refresh."""
        clock = [100.0]

        def sleep(secs):
            clock[0] += secs
        win = mock.Mock()
        win.getmaxyx.return_value = (24, 80)
        win.getch.side_effect = [-1] * 100 + [ord('q')]
        with mock.patch.object(bots, 'UNITS', [{'unit': 'a', 'name': 'A', 'log': 'x.log'}]), \
                mock.patch.object(bots.curses, 'curs_set'), \
                mock.patch.object(bots, 'init_colors', return_value={}), \
                mock.patch.object(bots, 'fetch_state', return_value={}), \
                mock.patch.object(bots, 'log_lines', return_value=[]), \
                mock.patch.object(bots.time, 'monotonic', side_effect=lambda: clock[0]), \
                mock.patch.object(bots.time, 'sleep', side_effect=sleep), \
                mock.patch.object(bots, 'usage_line',
                                  side_effect=[f'usage {i}' for i in range(200)]) as usage, \
                mock.patch.object(bots, 'snapshot_line', return_value='snapshots') as snapshots:
            bots.main(win)
        self.assertEqual((usage.call_count, snapshots.call_count), (3, 3))
        # Both lines are still drawn in every frame, and pick up new values.
        drawn = [call.args[2] for call in win.addnstr.call_args_list]
        self.assertEqual(len(drawn), 2 * 101)
        self.assertEqual(drawn[:2], ['usage 0', 'snapshots'])
        self.assertEqual(drawn[-2:], ['usage 2', 'snapshots'])


class TestColumnHeadings(unittest.TestCase):
    def test_first_frame_labels_every_column(self):
        screen = [[' '] * 80 for _ in range(24)]

        def addstr(y, x, text, attr=0):
            screen[y][x:x + len(text)] = text
        win = mock.Mock()
        win.getmaxyx.return_value = (24, 80)
        win.addstr.side_effect = addstr
        win.getch.side_effect = [ord('q')]
        state = {'ActiveState': 'active', 'SubState': 'running',
                 'MemoryCurrent': str(37 * 1024 * 1024), 'NRestarts': '4'}
        with mock.patch.object(bots, 'UNITS', [{'unit': 'a', 'name': 'Bot A', 'log': 'x.log'}]), \
                mock.patch.object(bots.curses, 'curs_set'), \
                mock.patch.object(bots, 'init_colors', return_value={}), \
                mock.patch.object(bots, 'fetch_state', return_value=state), \
                mock.patch.object(bots, 'log_lines', return_value=[]), \
                mock.patch.object(bots, 'usage_line', return_value=None), \
                mock.patch.object(bots, 'snapshot_line', return_value=None):
            bots.main(win)
        # The bot stays on row 2: headings use the row that was blank.
        headings, bot = ''.join(screen[1]), ''.join(screen[2])
        for heading, value in (('NAME', 'Bot A'), ('STATE', 'active (running)'),
                               ('UPTIME', '?'), ('MEMORY', '37 MB'), ('RESTARTS', '4')):
            with self.subTest(heading=heading):
                self.assertIn(heading, headings)
                self.assertTrue(bot.startswith(value, headings.index(heading)))


class TestHiddenErrors(unittest.TestCase):
    def pane(self, lines, note=''):
        """Draw a pane with room for three log lines; return its five rows."""
        win = mock.Mock()
        win.getmaxyx.return_value = (24, 80)
        rows = [[' '] * 80 for _ in range(5)]

        def addstr(y, x, text, attr=0):
            rows[y][x:x + len(text)] = text
        win.addstr.side_effect = addstr
        bots.draw_log_pane(win, {}, 0, 4, 'bot.log', lines, note)
        return [''.join(row) for row in rows]

    def bottom_border(self, lines):
        return self.pane(lines)[4]

    def test_no_match_note_displaces_no_log_line(self):
        lines = [f'line {i}' for i in range(9)]  # more than the pane can show
        unfiltered = self.pane(lines)
        filtered = self.pane(*bots.only_errors(lines))
        self.assertEqual(filtered[:4], unfiltered[:4])
        for row, text in zip(filtered[1:4], lines[-3:]):
            self.assertIn(text, row)
        self.assertIn(' No matching errors in loaded lines ', filtered[4])
        self.assertEqual(len(filtered[4]), 80)

    def test_counts_only_errors_above_the_pane(self):
        border = self.bottom_border(
            ['ERROR one', 'fine', 'login failed', 'ok', 'ok', 'visible error'])
        self.assertIn(' ↑ error/failed on 2 of the 3 lines above ', border)
        self.assertEqual(len(border), 80)

    def test_plain_border_when_nothing_is_hidden(self):
        plain = '└' + '─' * 78 + '┘'
        for lines in ([], ['error'], ['error'] * 3, ['fine'] * 9):
            with self.subTest(lines=lines):
                self.assertEqual(self.bottom_border(lines), plain)
