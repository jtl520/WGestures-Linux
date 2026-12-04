"""Command items must preserve shell syntax while keeping selected files literal."""
import contextlib
import io
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from wgestures import cli
from wgestures.panel import (PanelStore, create_default_panel, normalize_panel, panel_slots,
                             add_panel_page, capture_panel_item, transfer_panel_item)
from wgestures.panel_command import (command_with_file, panel_command_spec,
                                     launch_panel_command, _terminal_candidates)


class PanelCommandTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='crossgestures-command-')
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.file = self.directory / "中文 ' \" $(touch INJECTED) `touch BACKTICK` ; & %!.py"
        self.file.write_text('import json,os,sys\nprint(json.dumps([os.getcwd(),__file__,sys.argv[1:]]))\n')

    def item(self, target='printf test', **values):
        return dict(type='command', target=target, **values)

    def run_command(self, item, input=None):
        argv, _directory = panel_command_spec(item)
        return subprocess.run(argv, cwd='/', input=input, text=True, capture_output=True, timeout=5)

    def test_raw_shell_command_is_preserved_and_runs_pipelines_in_requested_directory(self):
        command = "  printf 'first\\nsecond\\n' | tail -n 1 > marker; pwd  "
        item = self.item(command, workingDirectory=str(self.directory), keepTerminalOpen=False)
        self.assertEqual(panel_command_spec(item)[0][-1], command)
        result = self.run_command(item)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), str(self.directory))
        self.assertEqual((self.directory / 'marker').read_text(), 'second\n')

    def test_file_path_is_literal_for_bare_and_whole_quoted_placeholders(self):
        for placeholder in ('{file}', "'{file}'", '"{file}"'):
            with self.subTest(placeholder=placeholder):
                item = self.item('/usr/bin/python3 ' + placeholder + " 'argument with spaces'",
                                 commandFile=str(self.file), keepTerminalOpen=False)
                result = self.run_command(item)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout),
                    [str(self.directory), str(self.file), ['argument with spaces']])
                self.assertFalse((self.directory / 'INJECTED').exists())
                self.assertFalse((self.directory / 'BACKTICK').exists())

    def test_multiple_placeholders_preserve_newline_and_trailing_space_in_filename(self):
        filename = self.directory / '文件\nwith trailing space '
        filename.write_text('test')
        command = "/usr/bin/python3 -c 'import json,sys; print(json.dumps(sys.argv[1:]))' {file} \"{file}\" '{file}'"
        result = self.run_command(self.item(command, commandFile=str(filename), keepTerminalOpen=False))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), [str(filename)] * 3)

    def test_no_placeholder_appends_one_file_argument(self):
        result = self.run_command(self.item('/usr/bin/python3', commandFile=str(self.file),
                                            keepTerminalOpen=False))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), [str(self.directory), str(self.file), []])

    def test_shell_operator_boundaries_and_multiple_lines(self):
        command = 'cat <{file} | cat;\n(cat {file})'
        result = self.run_command(self.item(command, commandFile=str(self.file), keepTerminalOpen=False))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, self.file.read_text() * 2)

    def test_ambiguous_placeholder_contexts_are_rejected(self):
        cases = ['cat pre{file}', 'cat {file}post', 'cat --file={file}',
                 'cat "prefix {file}"', "cat 'prefix {file}'", 'cat \\{file}',
                 'cat "\\{file}"', 'cat "{file}"post', "cat $'{file}'",
                 'echo `cat {file}`', 'echo safe # {file}', 'cat <<EOF\n{file}\nEOF']
        for command in cases:
            with self.subTest(command=command), self.assertRaisesRegex(ValueError, '单独|here-document'):
                command_with_file(command, str(self.file))

    def test_append_does_not_silently_absorb_file_into_quotes_or_comments(self):
        for command in ('echo # comment', "echo 'unfinished", 'echo \\', 'cat <<EOF\na\nEOF',
                        'printf "%s" # trailing comment\n', 'printf "%s" \\\n', 'cat\n  '):
            with self.subTest(command=command), self.assertRaisesRegex(ValueError, '追加文件'):
                command_with_file(command, str(self.file))

    def test_append_preserves_command_text_and_escaped_trailing_space(self):
        command = 'printf "%s\\n" escaped\\ '
        composed = command_with_file(command, str(self.file))
        self.assertTrue(composed.startswith(command + ' '))
        result = self.run_command(self.item(command, commandFile=str(self.file), keepTerminalOpen=False))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), ['escaped ', str(self.file)])

    def test_missing_file_empty_command_and_invalid_paths_have_specific_errors(self):
        for command in ('cat {file}', 'cat "{file}"'):
            with self.assertRaisesRegex(ValueError, '请先选择文件'):
                panel_command_spec(self.item(command))
        for command in ('', '   ', 'echo\0test', None):
            with self.assertRaisesRegex(ValueError, '有效的命令'):
                panel_command_spec(self.item(command))
        for filename in ('relative.py', '/tmp/bad\0path'):
            with self.assertRaisesRegex(ValueError, '文件绝对路径'):
                panel_command_spec(self.item('cat', commandFile=filename))
        with self.assertRaisesRegex(ValueError, '文件不存在'):
            panel_command_spec(self.item('cat', commandFile=str(self.directory / 'missing')))
        with self.assertRaisesRegex(ValueError, '工作目录不存在'):
            panel_command_spec(self.item('pwd', workingDirectory=str(self.directory / 'missing')))
        with self.assertRaisesRegex(ValueError, '工作目录绝对路径'):
            panel_command_spec(self.item('pwd', workingDirectory='relative'))

    def test_directory_priority_is_explicit_then_file_parent_then_home(self):
        directory = self.directory / 'other '
        directory.mkdir()
        item = self.item('/usr/bin/python3 {file}', commandFile=str(self.file),
                         workingDirectory=str(directory), keepTerminalOpen=False)
        self.assertEqual(json.loads(self.run_command(item).stdout)[0], str(directory))
        self.assertEqual(panel_command_spec(self.item('true'))[1], os.path.expanduser('~'))

    def test_default_hold_waits_for_enter_and_preserves_child_exit_code(self):
        argv, directory = panel_command_spec(self.item('exit 7', workingDirectory=str(self.directory)))
        process = subprocess.Popen(argv, cwd=directory, stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
        try:
            # The first output byte is written after the child exits; the
            # wrapper must still be waiting rather than exiting itself.
            self.assertEqual(process.stdout.read(1), b'\n')
            self.assertIsNone(process.poll())
            stdout, stderr = process.communicate(b'\n', timeout=5)
            self.assertEqual(process.returncode, 7, stderr)
            self.assertIn('按 Enter 关闭', stdout.decode())
        finally:
            if process.poll() is None: process.kill()
            process.wait()

    def test_close_option_does_not_wait_or_print_hold_prompt(self):
        result = self.run_command(self.item('exit 9', keepTerminalOpen=False))
        self.assertEqual(result.returncode, 9)
        self.assertEqual(result.stdout, '')

    def test_terminal_launch_uses_argv_and_supported_desktop_fallbacks(self):
        for available, desktop, expected in (
                ({'xdg-terminal-exec': '/usr/bin/xdg-terminal-exec', 'ptyxis': '/usr/bin/ptyxis'}, 'GNOME', ['xdg-terminal-exec', '--']),
                ({'ptyxis': '/usr/bin/ptyxis'}, 'GNOME', ['ptyxis', '--']),
                ({'xfce4-terminal': '/usr/bin/xfce4-terminal'}, 'XFCE', ['xfce4-terminal', '-x']),
                ({'konsole': '/usr/bin/konsole'}, 'KDE', ['konsole', '-e'])):
            with self.subTest(terminal=expected):
                popen = mock.Mock()
                popen.return_value.wait.return_value = 0
                item = self.item('printf test', workingDirectory=str(self.directory))
                launch_panel_command(item, popen=popen, which=available.get, desktop=desktop)
                argv = popen.call_args.args[0]
                self.assertEqual([os.path.basename(argv[0]), argv[1]], expected)
                self.assertEqual(argv[2:], panel_command_spec(item)[0])
                self.assertEqual(popen.call_args.kwargs,
                    dict(cwd=str(self.directory), close_fds=True, start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=mock.ANY))
                popen.return_value.wait.assert_called_once_with(timeout=0.35)
        self.assertEqual(_terminal_candidates('GNOME')[0][0], 'xdg-terminal-exec')

    def test_terminal_missing_and_spawn_failure_are_actionable(self):
        with self.assertRaisesRegex(ValueError, '未找到可用终端'):
            launch_panel_command(self.item(), which=lambda _: None)
        with self.assertRaisesRegex(ValueError, '无法打开终端'):
            launch_panel_command(self.item(), which=lambda _: '/missing',
                                 popen=mock.Mock(side_effect=OSError('not found')))

    def test_normalization_and_store_preserve_raw_text_and_both_options(self):
        config = create_default_panel()
        for index, keep in enumerate((True, False)):
            panel_slots(config)[index] = self.item('  python3 {file}  ',
                commandFile=str(self.file), keepTerminalOpen=keep,
                workingDirectory=str(self.directory), description='说明')
        panel_slots(config)[2] = self.item('printf hello')
        store = PanelStore(str(self.directory / 'panel.json'))
        store.save(config)
        slots = panel_slots(store.load()['config'])
        for index, keep in enumerate((True, False)):
            self.assertEqual(slots[index]['target'], '  python3 {file}  ')
            self.assertEqual(slots[index]['commandFile'], str(self.file))
            self.assertEqual(slots[index]['keepTerminalOpen'], keep)
            self.assertEqual(slots[index]['label'], '运行命令')
        self.assertTrue(slots[2]['keepTerminalOpen'])

    def test_normalization_rejects_bad_paths_without_dropping_only_the_path(self):
        for field, value in (('target', 'echo\0x'), ('target', 123), ('commandFile', 'relative'),
                             ('workingDirectory', 'relative'), ('commandFile', '/tmp/bad\0name')):
            config = create_default_panel()
            item = self.item()
            item[field] = value
            panel_slots(config)[0] = item
            with self.subTest(field=field, value=value):
                normalized = normalize_panel(config)
                self.assertIsNone(panel_slots(normalized['config'])[0])
                self.assertTrue(normalized['warnings'])

    def test_copy_and_cut_command_across_pages_preserve_file_and_hold_option(self):
        config = create_default_panel()
        first = config['activePageId']
        panel_slots(config)[0] = dict(id='command', label='脚本', **self.item(
            'python3 {file}', commandFile=str(self.file), keepTerminalOpen=False))
        second = add_panel_page(config)['id']
        source = capture_panel_item(config, first, 0)
        transfer_panel_item(config, source, second, 2, 'copy', capture_panel_item(config, second, 2))
        transfer_panel_item(config, source, second, 3, 'cut', capture_panel_item(config, second, 3))
        self.assertIsNone(panel_slots(config, first)[0])
        for item in panel_slots(normalize_panel(config)['config'], second)[2:4]:
            self.assertEqual(item['commandFile'], str(self.file))
            self.assertFalse(item['keepTerminalOpen'])
            self.assertEqual(item['target'], 'python3 {file}')

    def test_cli_accepts_command_editor_and_forwards_one_json_argument(self):
        self.assertEqual(cli.build_parser().parse_args(['--panel-edit', '2', '--panel-type', 'command']).panel_type, 'command')
        item = self.item('echo test')
        with mock.patch('wgestures.panel_command.launch_panel_command') as launch, \
                mock.patch.object(cli, 'collect_diagnostics') as diagnostics:
            self.assertEqual(cli.main(['--run-panel-command', json.dumps(item)]), 0)
            launch.assert_called_once_with(item)
            diagnostics.assert_not_called()

    def test_cli_reports_parse_and_launch_errors_without_opening_preferences(self):
        for payload in ('{bad json', 'null', json.dumps(self.item('cat {file}'))):
            with self.subTest(payload=payload), contextlib.redirect_stderr(io.StringIO()) as stderr, \
                    mock.patch.object(cli, '_settings') as settings:
                self.assertEqual(cli.main(['--run-panel-command', payload]), 4)
                self.assertIn('无法运行面板命令', stderr.getvalue())
                settings.assert_not_called()

    def cli_environment(self, launcher_source):
        directory = self.directory / 'bin'
        directory.mkdir()
        launcher = directory / 'xdg-terminal-exec'
        launcher.write_text(launcher_source)
        launcher.chmod(0o755)
        return dict(os.environ, PATH=str(directory))

    def test_real_cli_reports_immediate_terminal_failure_and_stderr(self):
        environment = self.cli_environment('#!/bin/sh\nprintf "terminal fixture failed\\n" >&2\nexit 42\n')
        result = subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1] / 'main.py'),
            '--run-panel-command', json.dumps(self.item('printf test'))], env=environment,
            capture_output=True, text=True, timeout=3)
        self.assertEqual(result.returncode, 4)
        self.assertIn('退出码 42', result.stderr)
        self.assertIn('terminal fixture failed', result.stderr)

    def test_real_cli_diagnostic_pipes_close_while_terminal_still_running(self):
        import time
        pid_file = self.directory / 'terminal.pid'
        environment = self.cli_environment('#!/bin/sh\nprintf "%s" "$$" > ' + shlex.quote(str(pid_file)) +
            '\nexec /bin/sleep 8\n')
        started = time.monotonic()
        try:
            result = subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1] / 'main.py'),
                '--run-panel-command', json.dumps(self.item('printf test'))], env=environment,
                capture_output=True, text=True, timeout=2)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertLess(time.monotonic() - started, 2)
            os.kill(int(pid_file.read_text()), 0)
        finally:
            if pid_file.exists():
                try: os.kill(int(pid_file.read_text()), 15)
                except ProcessLookupError: pass


if __name__ == '__main__':
    unittest.main()
