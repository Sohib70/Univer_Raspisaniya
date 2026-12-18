"""A fake ``docker`` CLI for the tests (the daemon is not available in CI / this sandbox).

It records every call. With ``simulate=True`` it also *behaves* like docker closely enough to run the whole provisioning
pipeline through the DockerRunner code path: ``run -d`` starts a local process in place of the container (web -> runserver
on the published port, worker -> celery), ``run --rm`` executes ``manage.py`` locally, bind-mounts of the env file are
honoured by pointing ``INSTANCE_ENV_FILE`` at the host path, and ``inspect`` / ``stop`` / ``rm`` act on those processes.
"""
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from apps.instance_manager.docker_runner import DockerError

WITH_VALUE = {"--name", "--label", "--network", "--restart", "--user", "--security-opt", "--cap-drop", "--memory", "--cpus",
              "-v", "-e", "-p"}


def parse_run(args):
    """-> dict(name, mounts, env_names, env_values, publish, image, command, flags, labels)"""
    out = {"name": None, "mounts": {}, "env": {}, "publish": None, "flags": set(), "labels": {}, "opts": {}}
    i = 1
    while i < len(args):
        a = args[i]
        if a in WITH_VALUE:
            v = args[i + 1]
            if a == "--name":
                out["name"] = v
            elif a == "-v":
                host, cont, *mode = v.split(":")
                out["mounts"][cont] = (host, mode[0] if mode else "rw")
            elif a == "-e":
                k, eq, val = v.partition("=")
                out["env"][k] = val if eq else None
            elif a == "-p":
                out["publish"] = v
            elif a == "--label":
                k, _, val = v.partition("=")
                out["labels"][k] = val
            else:
                out["opts"][a] = v
            i += 2
        elif a.startswith("-"):
            out["flags"].add(a)
            i += 1
        else:
            out["image"], out["command"] = a, list(args[i + 1:])
            return out
    raise ValueError("no image in docker run")


class FakeDocker:
    def __init__(self, simulate=False, template_dir=None):
        self.calls, self.simulate, self.template_dir = [], simulate, Path(template_dir) if template_dir else None
        self.containers = {}          # name -> {"spec": parsed, "proc": Popen | None, "running": bool}

    # ---- helpers -------------------------------------------------------------------------------
    def argvs(self, verb=None):
        return [c for c in self.calls if verb is None or c[0] == verb]

    def _local_env(self, spec, cli_env):
        env_file = spec["mounts"]["/data/instance.env"][0]
        env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "VIRTUAL_ENV", "PYTHONPATH") if k in os.environ}
        env["INSTANCE_ENV_FILE"] = env_file
        for k, v in spec["env"].items():
            if k != "INSTANCE_ENV_FILE" and v is None and cli_env and k in cli_env:
                env[k] = cli_env[k]            # "-e NAME": docker copies the value from the CLI's environment
        return env

    def _alive(self, c):
        p = c.get("proc")
        if p is None:
            return c["running"]
        return p.poll() is None

    def _kill(self, c):
        p = c.get("proc")
        if p and p.poll() is None:
            try:
                os.killpg(os.getpgid(p.pid), signal.SIGTERM)
                p.wait(timeout=10)
            except Exception:  # noqa: BLE001
                try:
                    os.killpg(os.getpgid(p.pid), signal.SIGKILL)
                except Exception:  # noqa: BLE001
                    pass
        c["running"] = False

    # ---- the CLI -------------------------------------------------------------------------------
    def run(self, *args, env=None, timeout=120, check=True):
        self.calls.append(tuple(args))
        verb = args[0]
        cp = lambda code=0, out="", err="": subprocess.CompletedProcess(args, code, out, err)  # noqa: E731
        if verb == "run" and "--rm" in args[:3] + tuple(args):
            return self._run_oneoff(args, env, timeout, check)
        if verb == "run":
            spec = parse_run(args)
            if spec["name"] in self.containers and self._alive(self.containers[spec["name"]]):
                raise DockerError(f"docker run failed: name {spec['name']} already in use")
            c = {"spec": spec, "proc": None, "running": True}
            if self.simulate:
                c["proc"] = self._spawn(spec)
            self.containers[spec["name"]] = c
            return cp(out="fakecontainerid\n")
        if verb == "inspect":
            name = args[-1]
            c = self.containers.get(name)
            if c is None:
                return cp(1, "", f"Error: No such object: {name}")
            return cp(out="true\n" if self._alive(c) else "false\n")
        if verb == "stop":
            for name in args[3:]:
                if name in self.containers:
                    self._kill(self.containers[name])
            return cp()
        if verb == "rm":
            for name in args[2:]:
                c = self.containers.pop(name, None)
                if c:
                    self._kill(c)
            return cp()
        if verb == "logs":
            return cp(out="log line\n")
        raise AssertionError(f"unexpected docker verb {verb}")

    def _spawn(self, spec):
        cmd = spec["command"]
        env = self._local_env(spec, None)
        if cmd[0] == "gunicorn":
            host_port = spec["publish"].split(":")[1]
            argv = [sys.executable, "manage.py", "runserver", f"127.0.0.1:{host_port}", "--noreload"]
        elif cmd[0] == "celery":
            argv = [sys.executable, "-m", *cmd]
        else:
            raise AssertionError(f"unknown container command {cmd}")
        log = open(Path(spec["mounts"]["/data/instance.env"][0]).parent / f"{spec['name']}.log", "ab")
        proc = subprocess.Popen(argv, cwd=self.template_dir, env=env, stdout=log, stderr=log, start_new_session=True)
        log.close()
        return proc

    def _run_oneoff(self, args, env, timeout, check):
        spec = parse_run(args)
        if not self.simulate:
            return subprocess.CompletedProcess(args, 0, "", "")
        assert spec["command"][:2] == ["python", "manage.py"], spec["command"]
        proc = subprocess.run([sys.executable, *spec["command"][1:]], cwd=self.template_dir,
                              env=self._local_env(spec, env), capture_output=True, text=True, timeout=timeout)
        if check and proc.returncode:
            raise DockerError(proc.stderr[-500:])
        return proc

    def cleanup(self):
        for c in list(self.containers.values()):
            self._kill(c)
        self.containers.clear()
