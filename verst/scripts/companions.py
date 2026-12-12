"""Verst companion manager. Checks never install or replace skills."""
import argparse
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request

OPEN = "vercel-labs/open-agents"
REV = "71cac9f3874b3fcd0082a3f3db7ce63db87feafd"
SKILLS = {
    "frontend-design": (OPEN, ".agents/skills/frontend-design", REV),
    "web-animation-design": (OPEN, ".agents/skills/web-animation-design", REV),
    "design-taste-frontend": ("Leonxlnx/taste-skill", "skills/taste-skill", "952435f63acece7d2fcb4b4d3c1786c1c43603e0"),
    "impeccable": ("pbakaus/impeccable", ".agents/skills/impeccable", "d5d8b7526ed8818e8715ae446ed60dc3d949c900"),
    "web-design-guidelines": ("vercel-labs/agent-skills", "skills/web-design-guidelines", "18e8440f8e9eebe072fe1617bf19af957e942a97"),
    "emil-design-eng": ("emilkowalski/skills", "skills/emil-design-eng", "8191efe18fc813cc77854c0b7dc10960d18130fa"),
}
VERSION = "0.9.129"
HOME = Path(os.environ.get("CODEX_HOME") or Path.home()/".codex").expanduser().resolve()
DEFAULT_HELPER = HOME/"skills/.system/skill-installer/scripts/install-skill-from-github.py"


def run(*cmd, timeout=30):
    p = subprocess.run(list(map(str, cmd)), capture_output=True, timeout=timeout)
    if p.returncode:
        raise RuntimeError(f"{Path(cmd[0]).name} exit {p.returncode}: " +
                           p.stderr.decode(errors="replace")[-350:])
    return p.stdout.decode(errors="replace").strip()


def valid(folder, name):
    file = folder/"SKILL.md"
    if not file.is_file():
        return False
    text = file.read_text(encoding="utf-8-sig")
    parts = text.split("---", 2)
    if len(parts) != 3 or parts[0].strip() or not parts[2].strip():
        return False
    fields = parts[1]
    return bool(re.search(r"(?m)^name:[ \t]*['\"]?" + re.escape(name) + r"['\"]?[ \t]*$", fields)
                and re.search(r"(?m)^description:[ \t]*\S", fields))


def locate(home, name):
    paths = [home/"skills"/name]
    if home == HOME:
        paths.append(Path.home()/".agents/skills"/name)
        paths.extend(p/".agents/skills"/name for p in (Path.cwd(), *Path.cwd().parents))
    return next((p for p in paths if os.path.lexists(p)), paths[0])


def publish(stage, target, name):
    if not valid(stage, name) or any(p.is_symlink() for p in stage.rglob("*")):
        raise ValueError("invalid skill: " + name)
    if os.path.lexists(target):
        raise FileExistsError(target)
    stage.rename(target)


def install_skill(home, name, target):
    repo, path, sha = SKILLS[name]
    if not DEFAULT_HELPER.is_file():
        raise FileNotFoundError("Codex skill-installer missing: " + str(DEFAULT_HELPER))
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        run(sys.executable, DEFAULT_HELPER, "--repo", repo, "--ref", sha,
            "--path", path, "--method", "download", "--dest", tmp, "--name", name, timeout=360)
        publish(Path(tmp)/name, target, name)


def binary(folder, name):
    return folder/("Scripts/"+name+".exe" if os.name == "nt" else "bin/"+name)


def graph(home, install):
    target = locate(home, "graphify")
    folder = home/"tools"/("graphify-" + VERSION)
    existing = [folder, home/"tools/graphify"]
    candidates = [binary(p, "graphify") for p in existing]
    if home == HOME and shutil.which("graphify"):
        candidates.append(Path(shutil.which("graphify")))
    cli = None
    for cmd in candidates:
        if cmd.is_file():
            try:
                version = run(cmd, "--version")
                cli = cmd
                break
            except (OSError, RuntimeError, subprocess.TimeoutExpired):
                print("graphify: broken CLI", cmd, flush=True)
    if os.path.lexists(target) and not valid(target, "graphify"):
        raise ValueError("existing graphify skill invalid; preserved")
    if install and (not cli or not target.exists()):
        if not (3, 11, 5) <= sys.version_info[:3] < (3, 15, 0):
            raise ValueError("Graphify requires Python 3.11.5–3.14")
        if not os.path.lexists(folder):
            run(sys.executable, "-m", "venv", folder, timeout=120)
            run(binary(folder, "python"), "-m", "pip", "install", "--only-binary=:all:",
                "--disable-pip-version-check", "graphifyy==" + VERSION, "anyio", timeout=600)
        cli = binary(folder, "graphify")
        version = run(cli, "--version")
        if not target.exists():
            package = Path(run(binary(folder, "python"), "-c",
                "import importlib.util; print(next(iter(importlib.util.find_spec('graphify').submodule_search_locations)))"))
            target.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
                stage = Path(tmp)/"graphify"
                shutil.copytree(package/"skills/codex", stage)
                shutil.copyfile(package/"skill-codex.md", stage/"SKILL.md")
                (stage/".graphify_version").write_text(VERSION, encoding="utf-8")
                publish(stage, target, "graphify")
    print("graphify: skill", "OK" if target.exists() else "missing",
          "CLI", (version + " " + str(cli)) if cli else "missing or broken", flush=True)
    return bool(cli and target.exists())


def updates(home, name):
    if name == "graphify":
        with urllib.request.urlopen("https://pypi.org/pypi/graphifyy/json", timeout=25) as r:
            latest = json.load(r)["info"]["version"]
        marker = locate(home, name)/".graphify_version"
        print("graphifyy: PyPI", latest, "installer", VERSION, "skill",
              marker.read_text().strip() if marker.is_file() else "unknown")
        return
    if name == "verst":
        repo, path = "Lsk453/verst", "verst"
        local = Path(__file__).resolve().parents[1]
    else:
        repo, path, _ = SKILLS[name]
        local = locate(home, name)
    if not valid(local, name):
        print(name, "not installed or invalid")
        return
    with tempfile.TemporaryDirectory() as tmp:
        run("git", "clone", "--quiet", "--depth=1", "--no-checkout", "--filter=blob:none",
            "https://github.com/" + repo + ".git", tmp, timeout=150)
        rev = run("git", "-C", tmp, "rev-parse", "--short", "HEAD")
        listing = run("git", "-C", tmp, "ls-tree", "-rz", "HEAD:" + path)
        files = {}
        for line in listing.split("\0"):
            if not line:
                continue
            info, filename = line.split("\t", 1)
            mode, kind, sha = info.split()
            if kind != "blob" or mode == "120000":
                raise ValueError("unexpected upstream file")
            files[filename] = sha
        if "SKILL.md" not in files:
            raise ValueError("unexpected upstream layout")
        def matches(filename, sha):
            p = local/filename
            if not p.resolve().is_relative_to(local.resolve()) or not p.is_file():
                return False
            data = p.read_bytes()
            for b in (data, data.replace(b"\r\n", b"\n")):
                if hashlib.sha1(f"blob {len(b)}\0".encode() + b).hexdigest() == sha:
                    return True
            return False
        changed = sum(not matches(filename, sha) for filename, sha in files.items())
        print(name, rev, "upstream files different/missing:", changed, "of", len(files))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["check", "install", "updates"])
    parser.add_argument("--home", type=Path, default=HOME)
    parser.add_argument("--yes", action="store_true", help="install after explicit approval")
    args = parser.parse_args()
    home = args.home.resolve()
    install = args.action == "install"
    if install and not args.yes:
        parser.error("Review check and obtain approval before install --yes")

    def task(name):
        try:
            if args.action == "updates":
                updates(home, name)
            elif name == "graphify":
                return graph(home, install)
            else:
                target = locate(home, name)
                if install and not os.path.lexists(target):
                    install_skill(home, name, target)
                ok = valid(target, name)
                print(name, "OK" if ok else "invalid" if target.exists() else "missing", target, flush=True)
                return ok
            return True
        except Exception as exc:
            print(name, "ERROR", str(exc), flush=True)
            return False

    names = [*SKILLS, "graphify"]
    if args.action == "updates":
        names.append("verst")
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(task, names))
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
