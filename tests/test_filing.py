from apltr.filing.device import Filing, check_collisions, file_node, normalise


def test_normalise_strips_spaces_and_punctuation():
    assert normalise("iPhone 15 Pro") == "iPhone15Pro"
    assert normalise("iPhone SE (2nd generation)") == "iPhoneSE2ndgeneration"
    assert normalise("HERO12 Black") == "HERO12Black"
    assert normalise("ILCE-7M3") == "ILCE-7M3"       # hyphens are kept


def test_normalise_empty_inputs():
    for bad in (None, "", "   ", "()", "!!!"):
        assert normalise(bad) is None


def test_normalise_is_stable():
    """Re-runs must never create a second folder for one phone."""
    assert normalise("iPhone 15 Pro") == normalise(" iPhone 15 Pro ")


def test_normalise_truncates():
    assert len(normalise("x" * 200)) == 64


def test_alias_wins_and_is_case_insensitive():
    a = {"iPhone SE (2nd generation)": "iPhoneSE2"}
    assert normalise("iPhone SE (2nd generation)", a) == "iPhoneSE2"
    assert normalise("iphone se (2ND GENERATION)", a) == "iPhoneSE2"


def test_collisions_detected_not_merged():
    assert check_collisions(["iPhone 15 Pro", "iPhone15Pro"], {}) == [
        ("iPhone 15 Pro", "iPhone15Pro", "iPhone15Pro")]
    assert check_collisions(["iPhone 14", "iPhone 15 Pro"], {}) == []


def _owner(m):
    return {"iPhone 15 Pro": "Daniel", "iPhone 14": "Dawn"}.get(m)


def test_known_model_files_and_maps_owner():
    f = file_node("iPhone 15 Pro", "photo", {}, _owner)
    assert f == Filing("iPhone15Pro", "Daniel", "model_match")


def test_unknown_model_is_foldered_not_quarantined():
    """The folder is a transcription, so an unknown model cannot be misfiled."""
    f = file_node("HERO12 Black", "photo", {}, _owner)
    assert f.model_folder == "HERO12Black"
    assert f.owner is None               # unmapped owner is fine
    assert f.reason == "model_match"


def test_no_model_photo_is_unsorted():
    assert file_node(None, "photo", {}, _owner) == Filing(None, None, "no_exif_model")


def test_standalone_video_is_unsorted():
    """Amazon video metadata has no make/model field at all, by design of theirs."""
    assert file_node(None, "video", {}, _owner) == Filing(None, None, "video_no_model")


def test_live_asset_inherits_parent_unconditionally():
    f = file_node(None, "video", {}, _owner, is_live_asset=True,
                  parent_folder="iPhone15Pro", parent_owner="Daniel")
    assert f == Filing("iPhone15Pro", "Daniel", "live_asset_inherit")
