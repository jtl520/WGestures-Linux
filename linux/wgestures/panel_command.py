"""Build and launch a panel shell command without interpreting file names."""
import os
import shlex
import shutil
import subprocess
import tempfile


_FILE_TOKEN = '{file}'
_TOKEN_BOUNDARIES = ';|&<>()'
_PLACEHOLDER_ERROR = '请将 {file} 单独填写为一个参数，不要放在其它文字、引号或转义内容中。'
_KEEP_OPEN_WRAPPER = '''cd "$1" || exit
/bin/sh -c "$2"
crossgestures_status=$?
printf '\\n命令已结束（退出码 %s）。按 Enter 关闭…' "$crossgestures_status"
IFS= read -r crossgestures_reply
exit "$crossgestures_status"
'''
_CLOSE_WRAPPER = 'cd "$1" || exit\nexec /bin/sh -c "$2"'


def _boundary(character):
    return not character or character.isspace() or character in _TOKEN_BOUNDARIES


def command_with_file(command, file_path=None):
    """Replace standalone placeholders in shell syntax with a quoted literal.

    The command is intentional shell code; the separately selected filename is
    data. We never substitute into an existing quoted/escaped word. An entire
    quoted placeholder is accepted by replacing its surrounding quotes too.
    """
    if not isinstance(command, str) or not command.strip() or '\0' in command:
        raise ValueError('请填写有效的命令。')
    if not file_path:
        if _FILE_TOKEN in command:
            raise ValueError('请先选择文件。')
        return command
    if not isinstance(file_path, str) or not os.path.isabs(file_path) or '\0' in file_path:
        raise ValueError('请选择有效的文件绝对路径。')
    literal = shlex.quote(file_path)
    spans, index, quote, comment = [], 0, None, False
    has_heredoc = False
    while index < len(command):
        character = command[index]
        if comment:
            if command.startswith(_FILE_TOKEN, index):
                raise ValueError(_PLACEHOLDER_ERROR)
            if character == '\n': comment = False
            index += 1
            continue
        if quote:
            if command.startswith(_FILE_TOKEN, index):
                raise ValueError(_PLACEHOLDER_ERROR)
            if character == '\\' and quote != "'":
                if command.startswith(_FILE_TOKEN, index + 1):
                    raise ValueError(_PLACEHOLDER_ERROR)
                index += 2
                continue
            if character == quote: quote = None
            index += 1
            continue
        if character == '\\':
            if command.startswith(_FILE_TOKEN, index + 1):
                raise ValueError(_PLACEHOLDER_ERROR)
            index += 2
            continue
        if character == '#' and (index == 0 or _boundary(command[index - 1])):
            comment = True
            index += 1
            continue
        if command.startswith('<<', index):
            has_heredoc = True
        token = next((value for value in (_FILE_TOKEN, "'{file}'", '"{file}"')
                      if command.startswith(value, index)), None)
        if token:
            end = index + len(token)
            before = command[index - 1] if index else ''
            after = command[end] if end < len(command) else ''
            if not _boundary(before) or not _boundary(after):
                raise ValueError(_PLACEHOLDER_ERROR)
            spans.append((index, end))
            index = end
            continue
        if character in ("'", '"', '`'):
            quote = character
        index += 1
    if spans and has_heredoc:
        raise ValueError('含 {file} 的命令不支持 here-document；请将文件单独作为命令参数。')
    if not spans:
        # A final comment or unterminated quote would absorb the appended path.
        trailing_space = command[len(command.rstrip()):]
        if (comment or quote or has_heredoc or command.endswith('\\') or
                '\n' in trailing_space or '\r' in trailing_space):
            raise ValueError('无法在这条命令后追加文件，请用独立的 {file} 指定文件位置。')
        return command + ' ' + literal
    result, previous = [], 0
    for start, end in spans:
        result.extend((command[previous:start], literal))
        previous = end
    result.append(command[previous:])
    return ''.join(result)


def panel_command_spec(item, check_paths=True):
    """Return (shell argv, working directory); validation never runs a command."""
    if not isinstance(item, dict) or item.get('type') != 'command':
        raise ValueError('无效的运行命令格子。')
    file_path = item.get('commandFile') or None
    command = command_with_file(item.get('target'), file_path)
    directory = item.get('workingDirectory') or None
    if directory and (not isinstance(directory, str) or not os.path.isabs(directory) or '\0' in directory):
        raise ValueError('请选择有效的工作目录绝对路径。')
    if check_paths:
        if file_path and not os.path.isfile(file_path):
            raise ValueError('文件不存在：' + file_path)
        if directory and not os.path.isdir(directory):
            raise ValueError('工作目录不存在：' + directory)
    directory = directory or (os.path.dirname(file_path) if file_path else os.path.expanduser('~'))
    keep_open = item.get('keepTerminalOpen') if type(item.get('keepTerminalOpen')) is bool else True
    # Server-backed terminals may choose their own working directory. The
    # fixed wrapper establishes it again, with both values passed as data.
    argv = ['/bin/sh', '-c', _KEEP_OPEN_WRAPPER if keep_open else _CLOSE_WRAPPER,
            'crossgestures-command', directory, command]
    return argv, directory


def _terminal_candidates(desktop=None):
    desktop = (desktop if desktop is not None else
               os.environ.get('XDG_CURRENT_DESKTOP') or os.environ.get('DESKTOP_SESSION') or '').lower()
    preferred = []
    for marker, candidates in (
            ('gnome', [('gnome-terminal', '--'), ('ptyxis', '--'), ('kgx', '-e')]),
            ('xfce', [('xfce4-terminal', '-x')]),
            ('kde', [('konsole', '-e')]), ('plasma', [('konsole', '-e')]),
            ('mate', [('mate-terminal', '-x')])):
        if marker in desktop: preferred.extend(candidates)
    candidates = [('xdg-terminal-exec', '--')] + preferred + [
        ('x-terminal-emulator', '-e'), ('gnome-terminal', '--'), ('ptyxis', '--'), ('kgx', '-e'),
        ('xfce4-terminal', '-x'), ('konsole', '-e'), ('mate-terminal', '-x'), ('xterm', '-e')]
    return list(dict.fromkeys(candidates))


def launch_panel_command(item, popen=None, which=None, desktop=None):
    argv, directory = panel_command_spec(item)
    which, popen = which or shutil.which, popen or subprocess.Popen
    for name, execute_option in _terminal_candidates(desktop):
        executable = which(name)
        if executable:
            command = [executable] + ([execute_option] if execute_option else []) + argv
            try:
                # The GNOME caller reads this helper's diagnostic pipes. A
                # resident terminal must not retain those pipes until its last
                # window closes. Keep a separate, short-lived error capture
                # for launchers that fail immediately, without waiting for an
                # interactive terminal or for the user's command to finish.
                with tempfile.TemporaryFile() as diagnostic:
                    process = popen(command, cwd=directory, close_fds=True, start_new_session=True,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=diagnostic)
                    try:
                        return_code = process.wait(timeout=0.35)
                    except subprocess.TimeoutExpired:
                        return process
                    if return_code:
                        diagnostic.seek(0)
                        detail = diagnostic.read(4096).decode('utf-8', 'replace').strip()
                        raise ValueError('终端进程未成功结束（退出码 {0}）{1}'.format(
                            return_code, '：' + detail if detail else '。'))
                    return process
            except OSError as error:
                raise ValueError('无法打开终端：' + str(error)) from error
    raise ValueError('未找到可用终端；请安装或启用系统终端后重试。')
