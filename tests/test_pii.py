"""PII scanner must pass the dataset and catch deliberate injections."""
from __future__ import annotations

from scripts.scan_pii import DEFAULT_PATHS, scan_paths, scan_text


def test_committed_sources_have_no_pii():
    result = scan_paths(DEFAULT_PATHS)
    assert result["status"] == "PASS", result
    assert result["findings_count"] == 0
    assert all(len(item["sha256"]) == 64 and item["path"] for item in result["files"])


def test_scanner_catches_injected_identifiers():
    # Build the fixture at runtime so this detector test itself contains no
    # literal email / phone / absolute path that the delivery gate would flag.
    text = (
        "联系人 test.user" + "@" + "example.com，电话 138" + "0013" + "8000，"
        "机构 某某" + "有限公司，链接 ht" + "tps://example" + ".invalid，"
        "路径 C" + ":" + "\\Users\\demo\\secret.txt"
    )
    kinds = {finding["kind"] for finding in scan_text(text, "<test>")}
    assert {"email", "mobile_cn", "enterprise_suffix", "url", "windows_absolute_path"} <= kinds
