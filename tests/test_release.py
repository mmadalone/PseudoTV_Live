"""release.py: prebuilt add-ons (PREBUILT_ADDONS), published from a release zip byte for byte.

Each case builds a small add-on zip under tmp_path/v<version>/ and points build_prebuilt_addon at it with a file://
URL, the same /v<version>/<id>-<version>.zip shape as a GitHub Release asset.
"""
import hashlib
import zipfile

import pytest

import release

ADDON_XML = """<?xml version="1.0" encoding="UTF-8"?>
<addon id="{id}" version="{version}" name="Test" provider-name="t">
  <extension point="xbmc.ui.screensaver" library_linux="lib.so.{version}"/>
  <extension point="xbmc.addon.metadata">
    <platform>linux-aarch64</platform>
    <assets>
      <icon>resources/icon.png</icon>
      <screenshot>resources/screenshot-01.jpg</screenshot>
    </assets>
  </extension>
</addon>
"""


def make_zip(tmp_path, addon_id="screensaver.test", version="1.2.3", xml_id=None, xml_version=None, top=None):
    folder = tmp_path / f"v{version}"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{addon_id}-{version}.zip"
    top = top or addon_id
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(f"{top}/addon.xml", ADDON_XML.format(id=xml_id or addon_id, version=xml_version or version))
        z.writestr(f"{top}/lib.so.{version}", b"\x7fELF binary")
        z.writestr(f"{top}/resources/icon.png", b"png")
        z.writestr(f"{top}/resources/screenshot-01.jpg", b"jpg")
    data = path.read_bytes()
    return path.as_uri(), hashlib.sha256(data).hexdigest(), data


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setattr(release, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(release, "SITE_DIR", tmp_path / "_site")
    return tmp_path / "_site"


def test_prebuilt_published_byte_for_byte_with_assets(tmp_path, site):
    url, sha, data = make_zip(tmp_path)
    root = release.build_prebuilt_addon("screensaver.test", url, sha)
    assert root.get("id") == "screensaver.test" and root.get("version") == "1.2.3"
    assert (site / "screensaver.test" / "screensaver.test-1.2.3.zip").read_bytes() == data
    assert (site / "screensaver.test" / "resources" / "icon.png").read_bytes() == b"png"
    assert (site / "screensaver.test" / "resources" / "screenshot-01.jpg").read_bytes() == b"jpg"
    assert b'id="screensaver.test"' in release.build_addons_xml([root])


def test_prebuilt_wrong_checksum_exits(tmp_path, site):
    url, _, _ = make_zip(tmp_path)
    with pytest.raises(SystemExit, match="sha256"):
        release.build_prebuilt_addon("screensaver.test", url, "0" * 64)
    assert not (site / "screensaver.test").exists()


def test_prebuilt_wrong_id_exits(tmp_path, site):
    url, sha, _ = make_zip(tmp_path, xml_id="screensaver.other")
    with pytest.raises(SystemExit, match="has id"):
        release.build_prebuilt_addon("screensaver.test", url, sha)


def test_prebuilt_version_must_match_url(tmp_path, site):
    url, sha, _ = make_zip(tmp_path, xml_version="1.2.4")
    with pytest.raises(SystemExit, match="does not match"):
        release.build_prebuilt_addon("screensaver.test", url, sha)


def test_prebuilt_zip_layout_checked(tmp_path, site):
    url, sha, _ = make_zip(tmp_path, top="somewhere.else")
    with pytest.raises(SystemExit, match="one screensaver.test/ folder"):
        release.build_prebuilt_addon("screensaver.test", url, sha)


def test_prebuilt_download_failure_exits(tmp_path, site):
    with pytest.raises(SystemExit, match="could not download"):
        release.build_prebuilt_addon("screensaver.test", (tmp_path / "v1.0.0" / "missing.zip").as_uri(), "0" * 64)
