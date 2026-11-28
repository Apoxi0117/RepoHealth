from repohealth.next_steps import next_steps, preferred_option
from repohealth.solutions import install_solution, named_installation


def example(name, options, **plan):
    return {
        "github": {
            "name": name,
            "revision": "a" * 40,
            "files": {"README.md": "README.md", "pyproject.toml": "pyproject.toml",
                      "docs/install.md": "docs/install.md"},
        },
        "python": {"current_version": "3.8.5", "requires_python": ">=3.11"},
        "run_plan": {"options": options, **plan},
    }


def source_option(blockers=(), pending=()):
    return {"kind": "default", "name": "Repository default", "status": "blocked" if blockers else "needs_verification",
            "blockers": list(blockers), "pending": list(pending), "source": "README.md"}


def test_whisper_actions_group_dependencies_and_offer_installation_guide():
    blockers = [
        {"kind": "dependency", "missing_package": "torch", "source": "pyproject.toml", "line": 12},
        {"kind": "dependency", "missing_package": "numpy", "source": "pyproject.toml", "line": 13},
        {"kind": "system_tool", "source": "README.md", "line": 32},
    ]
    option = source_option(blockers, [{"kind": "dependency_source", "source": "README.md", "line": 22}])
    actions = next_steps(example("openai/whisper", [option]))
    assert [item["title"] for item in actions] == ["先配置 FFmpeg", "补齐 Python 依赖"]
    assert actions[0]["url"].endswith("/README.md#L32")
    assert actions[1]["url"].endswith("/README.md#L22")
    assert "验证 FFmpeg" in actions[0]["detail"]


def test_selected_cpu_option_does_not_show_gpu_solutions():
    cpu = {"kind": "cpu", "name": "CPU mode", "source": "README.md", "line": 4,
           "status": "checks_passed", "blockers": [], "pending": []}
    gpu = {"kind": "gpu", "name": "GPU mode", "source": "README.md", "line": 9,
           "status": "blocked", "blockers": [{"kind": "cuda_toolkit", "source": "README.md", "line": 10}],
           "pending": []}
    report = example("owner/project", [gpu, cpu], first_to_try={"name": "CPU mode", "line": 4})
    assert preferred_option(report["run_plan"]) is cpu
    assert [action["title"] for action in next_steps(report, cpu)] == ["先尝试 CPU mode"]
    assert "CUDA Toolkit" in next_steps(report, gpu)[0]["title"]


def test_standalone_action_opens_same_repository_release_page():
    portable = {
        "kind": "portable", "name": "Windows standalone executable", "source": "README.md", "line": 98,
        "status": "needs_verification", "blockers": [], "pending": [],
        "portable": {"adapter_match": "platform_match",
                     "download_url": "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe"},
    }
    source = source_option([{"kind": "python", "source": "pyproject.toml"}])
    report = example("yt-dlp/yt-dlp", [source, portable], portable_to_check={"name": portable["name"], "line": 98})
    action, = next_steps(report)
    assert action["label"] == "查看 Windows 独立版"
    assert action["url"] == "https://github.com/yt-dlp/yt-dlp/releases/latest"
    portable["portable"]["download_url"] = "https://github.com/someone/other/releases/latest/download/demo.exe"
    assert next_steps(report)[0]["url"].endswith("/README.md#L98")


def test_vendor_portable_points_to_documentation():
    portable = {
        "kind": "portable", "name": "Windows Portable (Intel)", "source": "docs/install.md", "line": 40,
        "status": "needs_verification", "blockers": [], "pending": [],
        "portable": {"adapter_match": "vendor_match", "download_url": None},
    }
    report = example("vendor/project", [portable], portable_to_check={"name": portable["name"], "line": 40})
    action, = next_steps(report)
    assert action["title"] == "先看 Intel 便携版"
    assert action["url"].endswith("/docs/install.md#L40")


def test_local_python_conflict_has_plain_language_without_external_link():
    option = source_option([{"kind": "python", "source": "pyproject.toml [project].requires-python"}])
    report = example("owner/project", [option])
    del report["github"]
    action, = next_steps(report)
    assert action["title"] == "准备合适的 Python 版本"
    assert "3.8.5" in action["detail"] and ">=3.11" in action["detail"]
    assert action["url"] is None and action["source"] == "pyproject.toml"


def test_unknown_python_is_reviewed_before_installing_dependencies():
    option = source_option(
        [{"kind": "dependency", "missing_package": "engine", "source": "pyproject.toml"}],
        [{"kind": "python", "source": "pyproject.toml [project].requires-python"}],
    )
    actions = next_steps(example("owner/project", [option]))
    assert [item["title"] for item in actions] == ["先确认 Python 版本", "补齐 Python 依赖"]


def test_failed_github_manifest_fetch_suggests_recheck():
    report = example("owner/project", [source_option(pending=[
        {"kind": "python", "source": "pyproject.toml [project].requires-python"},
    ])])
    report["python"]["manifest_status"] = "rate_limited"
    action, = next_steps(report)
    assert action["title"] == "重新读取项目的 Python 要求"


def test_whisper_solution_has_ffmpeg_and_isolated_packaged_install_commands():
    blockers = [
        {"kind": "dependency", "missing_package": "torch", "source": "pyproject.toml"},
        {"kind": "system_tool", "source": "README.md", "line": 32},
    ]
    report = example("openai/whisper", [source_option(blockers)])
    report.update(
        repository="openai/whisper",
        utilities={"winget": True},
        named_installation={"package": "openai-whisper", "source": "README.md", "line": 22,
                            "repositories": ["openai/whisper"]},
        environment={"executable": r"C:\Users\O'Neil\Python\python.exe",
                     "solution_home": r"C:\Users\O'Neil\AppData\Local"},
    )
    report["python"]["status"] = "satisfied"
    ffmpeg, python = next_steps(report)
    assert ffmpeg["command"] == "winget install --id Gyan.FFmpeg --exact --source winget"
    assert r"O''Neil\Python\python.exe' -m venv " in python["command"]
    assert "-m pip install 'openai-whisper'" in python["command"]
    assert python["environment"].endswith(r"\Scripts\python.exe")
    assert python["url"].endswith("/README.md#L22")


def test_named_installation_rejects_extra_shell_text_and_unrelated_package():
    project = {"name": "example", "urls": {"source": "https://github.com/owner/example"}}
    text = "~~~sh\npip install example; echo extra\npip install another\n~~~\n"
    assert named_installation(project, text) is None
    result = named_installation(project, "~~~sh\npip install -U example\n~~~\n")
    assert result["package"] == "example" and result["repositories"] == ["owner/example"]
    assert named_installation(project, "    pip install -U example\n")["line"] == 1


def test_no_copyable_dependency_command_when_selected_python_is_incompatible():
    report = example("owner/project", [])
    report["python"]["status"] = "unsatisfied"
    assert install_solution(report, {}) is None
