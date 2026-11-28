from repohealth.desktop import finding_groups, option_status, split_options


def test_portable_matches_and_unmatched_options_have_distinct_labels():
    intel = {"status": "needs_verification", "portable": {"adapter_match": "vendor_match"}}
    cpu = {"status": "needs_verification", "portable": {"adapter_match": "cpu_documented"}}
    amd = {"status": "needs_verification", "portable": {"adapter_match": "not_detected"}}
    normal = {"status": "blocked"}
    assert split_options([normal, amd, cpu, intel]) == ([normal, cpu, intel], [amd])
    assert [option_status(option)[0] for option in (intel, cpu, amd)] == [
        "显卡匹配", "备选", "未匹配显卡",
    ]


def test_groups_repeated_installation_checks_and_missing_packages():
    blockers = [
        {"kind": "dependency", "missing_package": name, "source": "requirements.txt",
         "line": index, "reason": "missing"}
        for index, name in enumerate(("torch", "numpy"), 1)
    ]
    pending = [
        {"kind": "dependency_source", "source": "README.md", "line": line,
         "reason": "Review this installation command manually."}
        for line in (6, 10, 20, 25)
    ]
    report = {"run_plan": {"options": []}}
    missing, = finding_groups(blockers, report, blocked=True)
    assert "2" in missing["text"] and "torch" in missing["text"]
    assert missing["findings"] == blockers
    install, = finding_groups(pending, report)
    assert install["text"] == "安装方式需要确认。"
    assert install["findings"] == pending
