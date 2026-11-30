import sys

import pytest

from repohealth import installer
from repohealth.installer import available_source, missing_distribution, pip_progress, run_install


def test_pip_progress_uses_file_bytes_only_when_a_total_is_reported():
    assert pip_progress("Progress 256 of 1024")[1] == 25
    assert pip_progress("Progress 0 of 0")[1] is None
    assert pip_progress("  Collecting wheel==0.45.1") == ("第 2 步 / 共 4 步 · 正在解析依赖 wheel", None)
    assert pip_progress("Downloading wheel-0.45.1-py3-none-any.whl")[1] is None
    assert pip_progress("Installing collected packages: wheel") == ("第 3 步 / 共 4 步 · 正在安装依赖", None)
    assert pip_progress("Successfully installed wheel") is None


def test_failed_install_keeps_pip_error_after_reading_progress(tmp_path):
    progress = []
    command = [sys.executable, "-u", "-c", "print('Progress 25 of 100'); print('ERROR: example'); raise SystemExit(1)"]
    with pytest.raises(ValueError, match="ERROR: example"):
        run_install(command, tmp_path, 5, "安装 Python 依赖", progress=lambda *event: progress.append(event))
    assert progress == [("第 2 步 / 共 4 步 · 正在下载依赖包", 25)]


def test_source_offer_checks_name_version_python_and_yanked_status(monkeypatch):
    failure = "ERROR: Could not find a version that satisfies the requirement demo-pkg<4 (from versions: none)"
    requirement = missing_distribution(failure)
    assert str(requirement) == "demo-pkg<4"
    monkeypatch.setattr(installer, "pypi_distribution_files", lambda name: [
        {"filename": f"{name}-4.0.tar.gz"},
        {"filename": f"{name}-3.1.tar.gz", "requires-python": ">=3.9"},
        {"filename": f"{name}-3.0.tar.gz", "yanked": True},
        {"filename": f"{name}-2.5-py3-none-any.whl"},
        {"filename": f"{name}-2.0.tar.gz", "requires-python": ">=3.8"},
        {"filename": "other_pkg-2.9.tar.gz"},
    ])
    assert str(available_source(requirement, "3.8.5")) == "2.0"
    assert str(available_source(requirement, "3.9.0")) == "3.1"
    assert available_source(requirement, "3.7.0") is None
    assert missing_distribution("CERTIFICATE_VERIFY_FAILED\n" + failure) is None
    assert missing_distribution(failure.replace("demo-pkg<4", "demo @ https://example.invalid/demo.zip")) is None


def test_install_asks_before_relaxing_binary_rule_for_only_the_named_package(tmp_path, monkeypatch):
    prepared = tmp_path / "prepared"
    monkeypatch.setattr(installer, "prepared_root", lambda *_: prepared)
    monkeypatch.setattr(installer, "pypi_distribution_files", lambda name: [{"filename": f"{name}-1.0.tar.gz"}])
    attempts = []
    plan = {"repository": "test/project", "python": sys.executable, "home": str(tmp_path),
            "version": "3.8.5", "packages": ["demo", "other"]}

    def install(command, directory, timeout, description, **kwargs):
        if "pip" not in command:
            return
        attempts.append(command)
        if "--no-binary=demo" not in command:
            raise installer.InstallCommandError(
                description, "ERROR: Could not find a version that satisfies the requirement demo (from versions: none)"
            )

    monkeypatch.setattr(installer, "run_install", install)
    with pytest.raises(installer.SourceBuildRequired) as error:
        installer.install_dependencies(plan)
    assert error.value.name == "demo"
    assert not list(prepared.iterdir())
    assert len(attempts) == 1 and "--only-binary=:all:" in attempts[0]
    assert not any(flag.startswith("--no-binary") for flag in attempts[0])
    executable = installer.install_dependencies(plan, source_packages=("demo",))
    assert (executable.parent.parent / installer.READY).is_file()
    assert "--only-binary=:all:" in attempts[1] and "--no-binary=demo" in attempts[1]
