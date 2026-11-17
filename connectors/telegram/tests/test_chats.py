from connector_telegram import chats


def test_ref_accepts_explicit_forms_only():
    assert chats.ref(["@SyriaNews"]) == "syrianews"
    assert chats.ref(["https://t.me/syria_news/"]) == "syria_news"
    assert chats.ref(["t.me/syria_news"]) == "syria_news"
    assert chats.ref(["-1001234567890"]) == -1001234567890
    assert chats.ref(["Syria News", "SyriaNews", "t.me/+invitecode"]) is None


def test_ref_falls_back_to_aliases():
    assert chats.ref(["Syria news group", "@syria_news"]) == "syria_news"


def test_links_for_public_and_private_chats():
    assert chats.Chat("c", "n", "syria_news").link(42) == "https://t.me/syria_news/42"
    assert chats.Chat("c", "n", -1001234567890).link(42) == "https://t.me/c/1234567890/42"


def test_read_skips_channels_that_name_no_chat():
    class Api:
        def query(self, q, v):
            nodes = [
                {
                    "standard_id": "channel--1",
                    "name": "@good_group",
                    "aliases": None,
                    "stixCoreRelationships": {
                        "edges": [
                            {"node": {"to": {"standard_id": "location--syria"}}},
                            {"node": {"to": {}}},  # a target the token cannot see
                        ]
                    },
                },
                {"standard_id": "channel--2", "name": "no handle here", "aliases": []},
            ]
            return {
                "data": {
                    "channels": {
                        "edges": [{"node": n} for n in nodes],
                        "pageInfo": {"endCursor": None, "hasNextPage": False},
                    }
                }
            }

    assert chats.read(Api()) == [
        chats.Chat("channel--1", "@good_group", "good_group", ("location--syria",))
    ]
