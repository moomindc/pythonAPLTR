"""
Live Photos are a parent node with a LIVE_VIDEO child asset -- verified against the
live API 2026-12-05. These fixtures are trimmed copies of real responses.
"""
from apltr.api.models import Node
from apltr.filing.livephoto import (has_live_video, live_assets, motion_filename)

PARENT = {
    "id": "DoZCjXxeR_GZv8ptyYzo6w",
    "name": "2026-11-26_16-40-56_704.heic",
    "kind": "FILE", "status": "AVAILABLE", "ownerId": "OWNER",
    "childAssetTypeInfo": [{"assetType": "LIVE_VIDEO"}],
    "contentProperties": {
        "contentType": "image/heic", "extension": "heic", "size": 2628751,
        "md5": "a1318d6fb2722c080827c0bd8948e70f",
        "contentDate": "2026-11-26T16:40:56.000Z",
        "image": {"make": "Apple", "model": "iPhone 15 Pro",
                  "dateTimeOriginal": "2026:11:26 16:40:56",
                  "contentIdentifier": "C4D56753-B864-4F46-83D6-F0CC0CF7A9C2"},
    },
    "assets": [{
        "id": "ZJxR9u8GT6CLWwHzSJvD1w", "kind": "ASSET",
        "name": "2026-11-26_16-40-56_704.heic",      # NB: same name as parent
        "assetProperties": {"assetType": "LIVE_VIDEO"},
        "ownerId": "OWNER",
        "contentProperties": {"contentType": "video/quicktime", "extension": "qt",
                              "size": 4134796,
                              "md5": "1da174e0e50c4def1798f6070bd7c522",
                              "contentDate": "2026-11-26T16:40:56.000Z"},
    }],
}

JPEG_NO_LIVE = {        # Dawn's iPhone 14: uploads JPEG, motion already discarded
    "id": "X", "name": "2026-11-26_21-13-20_662.jpeg", "kind": "FILE",
    "childAssetTypeInfo": [], "assets": None,
    "contentProperties": {"contentType": "image/jpeg", "extension": "jpeg",
                          "size": 100, "md5": "d", "contentDate": "2026-11-26T21:13:20.000Z",
                          "image": {"model": "iPhone 14"}},
}


def test_detects_live_video():
    assert has_live_video(Node.model_validate(PARENT)) is True
    assert has_live_video(Node.model_validate(JPEG_NO_LIVE)) is False


def test_extracts_asset_with_its_own_identity():
    a = live_assets(Node.model_validate(PARENT))
    assert len(a) == 1
    asset = a[0]
    assert asset.asset_id == "ZJxR9u8GT6CLWwHzSJvD1w"
    assert asset.parent_node_id == PARENT["id"]
    assert asset.md5 == "1da174e0e50c4def1798f6070bd7c522"
    assert asset.size == 4134796
    assert asset.extension == "qt"


def test_no_assets_yields_nothing():
    assert live_assets(Node.model_validate(JPEG_NO_LIVE)) == []


def test_non_live_assets_are_ignored():
    node = dict(PARENT)
    node["assets"] = [{"id": "z", "assetProperties": {"assetType": "THUMBNAIL"},
                       "contentProperties": {"md5": "m", "size": 1}}]
    assert live_assets(Node.model_validate(node)) == []


def test_asset_missing_md5_is_rejected():
    node = dict(PARENT)
    node["assets"] = [{"id": "z", "assetProperties": {"assetType": "LIVE_VIDEO"},
                       "contentProperties": {"size": 1}}]
    assert live_assets(Node.model_validate(node)) == []


def test_motion_filename_renames_qt_to_mov():
    """The asset's API name is '...heic'; the stem must come from the parent."""
    assert motion_filename("2026-11-26_16-40-56_704.heic", "qt", True) \
        == "2026-11-26_16-40-56_704.MOV"


def test_motion_filename_can_preserve_qt():
    assert motion_filename("a.heic", "qt", False) == "a.QT"


def test_node_helpers():
    n = Node.model_validate(PARENT)
    assert n.media_kind == "photo"
    assert n.camera_model == "iPhone 15 Pro"
    assert n.stem == "2026-11-26_16-40-56_704"


TWIN = {        # VERIFIED 2026-12-06: one still, the same motion asset listed twice
    "id": "_gVyBWyhTVuNvGfn0yY9yw",
    "name": "2026-03-07_09-58-24_402.jpeg", "kind": "FILE", "ownerId": "OWNER",
    "childAssetTypeInfo": [{"assetType": "LIVE_VIDEO"}],
    "contentProperties": {"contentType": "image/jpeg", "extension": "jpeg",
                          "size": 2394854, "md5": "be78727590a131f389ace61044bd0f45",
                          "contentDate": "2026-03-07T09:58:24.402Z",
                          "image": {"model": "iPhone 14"}},
    "assets": [
        {"id": "ChG_hDeWQgGgTO38ax2WmQ", "assetProperties": {"assetType": "LIVE_VIDEO"},
         "createdDate": "2026-03-07T10:15:09.310Z",
         "contentProperties": {"contentType": "video/quicktime", "extension": "qt",
                               "size": 4892024,
                               "md5": "d094c863ceb5f05aca74843e766c8481"}},
        {"id": "zKcdLB4wSauu3afYa4PANA", "assetProperties": {"assetType": "LIVE_VIDEO"},
         "createdDate": "2026-03-07T10:13:55.976Z",
         "contentProperties": {"contentType": "video/quicktime", "extension": "qt",
                               "size": 4892024,
                               "md5": "d094c863ceb5f05aca74843e766c8481"}},
    ],
}


def test_byte_identical_twin_assets_collapse_to_one():
    """Both twins file to one name; two node rows would collide in the ledger."""
    a = live_assets(Node.model_validate(TWIN))
    assert len(a) == 1
    assert a[0].asset_id == "zKcdLB4wSauu3afYa4PANA"      # earliest createdDate


def test_twin_dedupe_is_stable_without_created_dates():
    node = dict(TWIN)
    node["assets"] = [{k: v for k, v in a.items() if k != "createdDate"}
                      for a in TWIN["assets"]]
    a = live_assets(Node.model_validate(node))
    assert [x.asset_id for x in a] == ["ChG_hDeWQgGgTO38ax2WmQ"]   # lowest id wins


def test_distinct_motion_assets_are_both_kept():
    node = dict(TWIN)
    second = {**TWIN["assets"][1]}
    second["contentProperties"] = {**second["contentProperties"], "md5": "different"}
    node["assets"] = [TWIN["assets"][0], second]
    assert len(live_assets(Node.model_validate(node))) == 2
