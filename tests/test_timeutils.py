from tiktok_marketing.timeutils import iso_from_timestamp


def test_iso_from_timestamp():
    assert iso_from_timestamp(1700000000).startswith("2023-11-14T22:13:20")
    assert iso_from_timestamp(None) == ""
    assert iso_from_timestamp(0) == ""
