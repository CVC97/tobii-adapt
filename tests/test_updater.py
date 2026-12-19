import pytest

from tobii_adapt import updater


def test_version_compare():
    assert updater.is_newer("0.2.0", "0.1.9")
    assert updater.is_newer("v1.0.0", "0.99.99")
    assert not updater.is_newer("0.1.0", "0.1.0")
    assert not updater.is_newer("0.0.9", "0.1.0")
    with pytest.raises(ValueError):
        updater.parse_version("1.0")


def test_parse_release():
    data = {
        "tag_name": "v0.3.1",
        "body": "notes",
        "assets": [
            {"name": "tobii_adapt-0.3.1-setup.exe", "url": "https://api/x/1"},
            {"name": "SHA256SUMS.txt", "url": "https://api/x/2"},
        ],
    }
    r = updater.parse_release(data)
    assert r.version == "0.3.1" and r.installer_url.endswith("/1") and r.sums_url.endswith("/2")


def test_parse_release_without_installer():
    with pytest.raises(updater.UpdateError):
        updater.parse_release({"tag_name": "v1.0.0", "assets": []})


def test_parse_sums():
    text = "abc123  tobii_adapt-0.3.1-setup.exe\nDEF *other.bin\n"
    assert updater.parse_sums(text) == {"tobii_adapt-0.3.1-setup.exe": "abc123", "other.bin": "def"}


def test_unconfigured_repo():
    with pytest.raises(updater.UpdateError, match="not configured"):
        updater.latest_release("OWNER/tobii_adapt")
