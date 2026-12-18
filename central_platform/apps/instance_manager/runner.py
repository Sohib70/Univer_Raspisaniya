"""Starts / stops a university's web process AND its Celery worker.

Two backends, chosen by ``settings.INSTANCE_RUNNER``:

* ``process`` (default): OS processes started from the instance's release directory (see ``CodeRelease``).
  Web server = ``runserver`` (dev) or ``gunicorn`` (``PROCESS_WEB_SERVER``); the worker is
  ``celery -A config.celery worker -Q <slug>`` so the generator of ONE university never competes with another's.
* ``docker``: one web + one worker container per university (see ``docker_runner.py``).

The module-level functions below are the stable API used by provisioning, monitoring, backups and upgrades.
"""
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from django.conf import settings

# Only these variables are inherited from the central process. Everything else (central DB
# credentials, FIELD_ENCRYPTION_KEY, another instance's DB_*/SECRET_KEY, ...) must NOT reach an instance.
ENV_PASSTHROUGH = ("PATH", "HOME", "LANG", "LC_ALL", "TZ", "TMPDIR", "VIRTUAL_ENV", "PYTHONPATH", "PYTHONUNBUFFERED")


def instance_env(instance, extra=None):
    env = {k: os.environ[k] for k in ENV_PASSTHROUGH if k in os.environ}
    env["INSTANCE_ENV_FILE"] = str(Path(instance.instance_dir) / ".env")
    env.update(extra or {})
    return env


def is_alive(pid):
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    # a zombie child of ours counts as dead
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return True


def _terminate(pid, grace):
    """SIGTERM the whole process group, SIGKILL after ``grace`` seconds, and reap it if it is our child."""
    if not is_alive(pid):
        return
    try:
        os.killpg(os.getpgid(pid), signal.SIGTERM)
    except OSError:
        pass
    for __ in range(int(grace * 10)):
        if not is_alive(pid):
            break
        time.sleep(0.1)
    else:
        try:
            os.killpg(os.getpgid(pid), signal.SIGKILL)
        except OSError:
            pass
    try:
        os.waitpid(pid, os.WNOHANG)
    except ChildProcessError:
        pass


class ProcessRunner:
    name = "process"

    # ---- where the code comes from -------------------------------------------------------------
    def code_dir(self, instance):
        rel = instance.release if instance.release_id else None
        if rel is not None and rel.code_dir:
            return Path(rel.code_dir)
        return Path(settings.INSTANCE_TEMPLATE_DIR)

    def media_root_for_env(self, instance):
        return str(Path(instance.instance_dir) / "media")

    def base_url(self, instance):
        tpl = settings.INSTANCE_URL_TEMPLATE or "http://127.0.0.1:{port}"
        return tpl.format(port=instance.port, slug=instance.university.slug)

    # ---- one-off management commands -----------------------------------------------------------
    def run_manage(self, instance, *args, extra_env=None, timeout=300):
        return subprocess.run([sys.executable, "manage.py", *args], cwd=self.code_dir(instance),
                              env=instance_env(instance, extra_env), capture_output=True, text=True, timeout=timeout)

    # ---- liveness --------------------------------------------------------------------------------
    def web_alive(self, instance):
        return is_alive(instance.pid)

    def worker_alive(self, instance):
        return is_alive(instance.worker_pid)

    # ---- lifecycle -------------------------------------------------------------------------------
    def _spawn(self, instance, argv, logname):
        with open(Path(instance.instance_dir) / logname, "ab") as log:
            proc = subprocess.Popen(argv, cwd=self.code_dir(instance), env=instance_env(instance), stdout=log, stderr=log,
                                    start_new_session=True)
        return proc.pid

    def _web_argv(self, instance):
        if settings.PROCESS_WEB_SERVER == "gunicorn":
            return [sys.executable, "-m", "gunicorn", "config.wsgi:application", "--bind", f"127.0.0.1:{instance.port}",
                    "--workers", str(settings.PROCESS_WEB_WORKERS), "--access-logfile", "-", "--error-logfile", "-"]
        return [sys.executable, "manage.py", "runserver", f"127.0.0.1:{instance.port}", "--noreload"]

    def _worker_argv(self, instance):
        slug = instance.university.slug
        return [sys.executable, "-m", "celery", "-A", "config.celery", "worker", "-Q", slug, "-n", f"{slug}@%h",
                "--concurrency=1", "-l", "info"]

    def start_worker(self, instance):
        if not is_alive(instance.worker_pid):
            instance.worker_pid = self._spawn(instance, self._worker_argv(instance), "worker.log")
            instance.save(update_fields=["worker_pid"])
        return instance.worker_pid

    def start(self, instance):
        if not is_alive(instance.pid):
            instance.pid = self._spawn(instance, self._web_argv(instance), "instance.log")
        instance.state = instance.State.RUNNING
        instance.save(update_fields=["pid", "state"])
        self.start_worker(instance)
        return instance.pid

    def stop(self, instance):
        _terminate(instance.pid, 5)
        _terminate(instance.worker_pid, 15)   # warm shutdown: give a running generator step time to end
        instance.pid = None
        instance.worker_pid = None
        instance.state = instance.State.STOPPED
        instance.save(update_fields=["pid", "worker_pid", "state"])


PROCESS = ProcessRunner()


def backend():
    if settings.INSTANCE_RUNNER == "docker":
        from .docker_runner import get_docker_runner

        return get_docker_runner()
    return PROCESS


# ---- stable module-level API (delegates to the active backend) -----------------------------------------
def run_manage(instance, *args, extra_env=None, timeout=300):
    return backend().run_manage(instance, *args, extra_env=extra_env, timeout=timeout)


def start(instance):
    return backend().start(instance)


def stop(instance):
    return backend().stop(instance)


def web_alive(instance):
    return backend().web_alive(instance)


def worker_alive(instance):
    return backend().worker_alive(instance)


def start_worker(instance):
    return backend().start_worker(instance)


def base_url(instance):
    return backend().base_url(instance)


def code_dir(instance):
    return backend().code_dir(instance)


def media_root_for_env(instance):
    return backend().media_root_for_env(instance)
