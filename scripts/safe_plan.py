"""Local, read-only planning. Never use an unrestricted fallback."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BWRAP = '/usr/bin/bwrap'
CODEX = '/usr/lib/chatgpt/resources/codex'
READ_ONLY = [CODEX, '--sandbox', 'read-only', '--ask-for-approval', 'never']
MOUNTS = ('AGENTS.md', 'GEMINI.md', 'Master-Prompt.md', 'scripts',
          '.agents/skills', 'jobs', 'media')
HIDDEN = ('analysis', 'exports', 'out', 'previews', 'temp', 'assets', '.codex')


def sandbox(root, program):
    command = [BWRAP, '--unshare-user', '--unshare-all', '--disable-userns', '--die-with-parent',
               '--new-session', '--cap-drop', 'ALL', '--clearenv',
               '--setenv', 'PATH', '/usr/bin', '--setenv', 'HOME', '/tmp',
               '--setenv', 'LANG', 'C.UTF-8', '--ro-bind', '/usr', '/usr',
               '--symlink', 'usr/lib', '/lib', '--symlink', 'usr/lib64', '/lib64',
               '--symlink', 'usr/bin', '/bin', '--dev', '/dev', '--proc', '/proc',
               '--tmpfs', '/tmp', '--tmpfs', '/studio']
    for name in MOUNTS:
        path = root / name
        if path.resolve(strict=True) != path:
            raise ValueError(f'Linked input refused: {name}')
        command.extend(['--ro-bind', str(path), '/studio/' + name])
    command.extend(['--remount-ro', '/studio', '--chdir', '/studio', '--',
                    '/usr/bin/python3', '-I', '-B', *program])
    subprocess.run(command, check=True, stdin=subprocess.DEVNULL, close_fds=True,
                   env={'PATH':'/usr/bin','LANG':'C.UTF-8'})


def verify():
    # Only synthetic files. A failed restriction can never touch the real originals.
    with tempfile.TemporaryDirectory(prefix='studio-boundary-') as work:
        root = Path(work).resolve()
        for name in MOUNTS + HIDDEN:
            path = root / name
            if path.suffix == '.md':
                path.write_text('sample')
            else:
                path.mkdir(parents=True)
                (path/'sample').write_text('sample')
        sandbox(root, ['-c', CHECK])
    print('OK: read-only inputs, private temporary storage, no export or desktop access')


CHECK = """
import errno, os
from pathlib import Path
for name in ('AGENTS.md','Master-Prompt.md','GEMINI.md','scripts/sample',
             'media/sample','jobs/sample','.agents/skills/sample'):
    path = Path(name)
    if path.read_text() != 'sample':
        raise RuntimeError('missing input')
    try:
        path.write_text('blocked')
    except OSError as e:
        if e.errno != errno.EROFS:
            raise
    else:
        raise RuntimeError('writable input')
for name in ('exports','out','analysis','previews','temp','assets','.codex'):
    if Path(name).exists():
        raise RuntimeError('unexpected mount')
    try:
        Path(name).mkdir()
    except OSError as e:
        if e.errno != errno.EROFS:
            raise
    else:
        raise RuntimeError('writable root')
if any(os.getenv(k) for k in ('DISPLAY','WAYLAND_DISPLAY','DBUS_SESSION_BUS_ADDRESS','XAUTHORITY')):
    raise RuntimeError('desktop environment inherited')
if any(Path(p).exists() for p in ('/tmp/.X11-unix', '/run/user', '/home')):
    raise RuntimeError('unexpected host directory')
Path('/tmp/test').write_text('private')
"""


def codex_check():
    # Check the effective policy in this project before starting any session.
    env = os.environ.copy()
    for key in ('DISPLAY', 'WAYLAND_DISPLAY', 'XAUTHORITY', 'DBUS_SESSION_BUS_ADDRESS',
                'SSH_AUTH_SOCK', 'AT_SPI_BUS_ADDRESS'):
        env.pop(key, None)
    paths = ['.', 'media', 'exports', 'out', 'previews', 'analysis', 'scripts',
             'scripts/approval.py', 'scripts/workflow.py', 'scripts/decision_panel.py',
             'studio.py', 'vengeance', 'AGENTS.md', 'GEMINI.md', 'Master-Prompt.md']
    test = """
import os, sys
if not os.path.samefile('.', sys.argv[1]):
    sys.exit('Wrong project')
for path in sys.argv[2:]:
    if not os.path.exists(path) or os.access(path, os.W_OK):
        sys.exit('Read-only policy not confirmed: ' + path)
print('Codex read-only OK')
"""
    subprocess.run([*READ_ONLY, 'sandbox', '--', '/usr/bin/python3', '-I', '-B',
                    '-c', test, str(ROOT), *paths], cwd=ROOT, env=env, check=True,
                   stdin=subprocess.DEVNULL, timeout=30)
    return env


def main(args):
    if args == ['check']:
        verify()
        codex_check()
    elif args and args[0] == 'skills':
        sandbox(ROOT, ['scripts/skill_plan.py', *args[1:]])
    elif args == ['codex']:
        # Separate CLI session. No arbitrary flags, prompts or escalation.
        os.chdir(ROOT)
        os.execve(CODEX, READ_ONLY, codex_check())
    else:
        raise ValueError('Usage: ./vengeance safe check | skills [planner options] | codex')


if __name__ == '__main__':
    try:
        main(sys.argv[1:])
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        if isinstance(exc, subprocess.CalledProcessError):
            sys.exit(f'Sandbox stopped ({exc.returncode}). No fallback.')
        sys.exit(str(exc))
