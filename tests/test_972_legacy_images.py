import importlib.util
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS = ROOT / "tests"


def _load_native_deps():
    spec = importlib.util.spec_from_file_location(
        "native_deps_972", TESTS / "test_972_batch_native_deps.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def mjs_read_dirs():
    top = {p.name for p in ROOT.iterdir() if p.is_dir()}
    found = set()
    for f in TESTS.rglob("*.mjs"):
        text = f.read_text()
        for m in re.finditer(r"'\.\.'\s*,\s*'([^'/]+)", text):
            found.add(m.group(1))
        for m in re.finditer(r"['\"`]([A-Za-z0-9_.-]+)/[^'\"`]*['\"`]", text):
            if m.group(1) in top:
                found.add(m.group(1))
    found.discard("..")
    return found & top


def dockerfile_copied_dirs(path):
    text = path.read_text().replace("\\\n", " ")
    copied = set()
    for line in text.splitlines():
        parts = line.split()
        if parts and parts[0].upper() == "COPY":
            args = [a for a in parts[1:] if not a.startswith("--")]
            for src in args[:-1]:
                copied.add(src.strip("./").split("/")[0] if src not in (".", "./") else ".")
    return copied


def service_block(name):
    text = (ROOT / "docker-compose.test.yml").read_text()
    m = re.search(rf"^  {re.escape(name)}:\n((?:    .*\n|\n)*)", text, re.M)
    return m.group(1) if m else ""


class NodeImageTests(unittest.TestCase):
    def test_mjs_tests_read_at_least_static_templates_tests(self):
        self.assertTrue({"static", "templates", "tests"} <= mjs_read_dirs() | {"tests"})

    def test_node_image_copies_every_dir_the_mjs_tests_read(self):
        copied = dockerfile_copied_dirs(ROOT / "docker" / "node-tests.Dockerfile")
        for d in sorted(mjs_read_dirs() | {"tests"}):
            self.assertIn(d, copied, f"tests/*.mjs read {d}/ but docker/node-tests.Dockerfile does not COPY it")


class PytestImageTests(unittest.TestCase):
    def test_pytest_image_installs_apt_libs_for_pinned_requirements(self):
        nd = _load_native_deps()
        text = (ROOT / "docker" / "pytest.Dockerfile").read_text().replace("\\\n", " ")
        pkgs = set()
        for line in text.splitlines():
            if "apt-get install" in line:
                tail = re.split(r"&&|;", line.split("apt-get install", 1)[1])[0]
                pkgs.update(t for t in tail.split() if not t.startswith("-"))
        present = nd.requirement_names()
        self.assertIn("cairosvg", present)
        for name, apt in nd.NEEDS_SYSTEM_LIB.items():
            if name in present:
                self.assertIn(apt, pkgs, f"{name} needs {apt} in docker/pytest.Dockerfile apt-get install")


class LegacyServiceOutputTests(unittest.TestCase):
    CASES = (("pytest", "pytest-output.txt", "bash"), ("node-tests", "node-output.txt", "sh"))

    def test_services_mount_out_from_host_test_output(self):
        for svc, _, _ in self.CASES:
            block = service_block(svc)
            self.assertTrue(block, f"service {svc} not found")
            self.assertRegex(block, r"-\s*\./test-output:/out\b", svc)

    def test_services_tee_to_named_file_with_pipefail(self):
        for svc, fname, shell in self.CASES:
            block = service_block(svc)
            self.assertIn(f"/out/{fname}", block, svc)
            self.assertRegex(block, r"2>&1\s*\|\s*tee\b", svc)
            self.assertIn("set -o pipefail", block, svc)
            self.assertRegex(block, rf"\[\"{shell}\",\s*\"-c\"", svc)

    def test_services_run_as_a_user_that_can_be_matched_to_the_host_dir(self):
        for svc, _, _ in self.CASES:
            self.assertRegex(service_block(svc), r"user:\s*\"\$\{TEST_UID:-1000\}:\$\{TEST_GID:-1000\}\"", svc)

    def test_test_output_is_ignored_by_git_and_docker(self):
        for f in (".gitignore", ".dockerignore"):
            lines = [l.strip() for l in (ROOT / f).read_text().splitlines()]
            self.assertTrue(any(l.strip("/") == "test-output" for l in lines), f)


if __name__ == "__main__":
    unittest.main()
