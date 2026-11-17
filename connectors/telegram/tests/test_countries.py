from connector_telegram import countries
from connector_telegram.countries import Country

SYRIA = Country(
    "location--syria", ("Syrian Arab Republic", "Syria", "\u0633\u0648\u0631\u064a\u0627")
)
US = Country("location--us", ("United States of America",))


class Api:
    def query(self, q, v):
        nodes = [
            {"standard_id": "location--syria", "name": "Syrian Arab Republic",
             "x_opencti_aliases": ["SYR", "SY", "Syria", "\u0633\u0648\u0631\u064a\u0627"]},
            {"standard_id": "location--us", "name": "United States of America",
             "x_opencti_aliases": ["USA", "US"]},
        ]  # fmt: skip
        page = {"edges": [{"node": n} for n in nodes]}
        return {"data": {"countries": page | {"pageInfo": {"hasNextPage": False}}}}


def test_read_skips_iso_code_aliases():
    assert countries.read(Api()) == [SYRIA, US]


def test_english_and_arabic_names_with_joined_forms():
    assert countries.mentioned("Fresh leak from Syria today", [SYRIA, US]) == ["location--syria"]
    assert countries.mentioned(
        "\u062a\u0633\u0631\u064a\u0628 \u062c\u062f\u064a\u062f \u0628\u0633\u0648\u0631\u064a\u0627",  # noqa: E501
        [SYRIA, US],
    ) == ["location--syria"]
    assert countries.mentioned(
        "\u062d\u0643\u0648\u0645\u0629 \u0627\u0644\u0633\u0648\u0631\u064a\u064a\u0646", [SYRIA]
    ) == ["location--syria"]


def test_short_arabic_names_are_kept():
    egypt = "\u0645\u0635\u0631"
    api = Api()
    api.query = lambda q, v: {"data": {"countries": {"edges": [{"node": {
        "standard_id": "location--egypt", "name": "Egypt", "x_opencti_aliases": ["EG", egypt]}}],
        "pageInfo": {"hasNextPage": False}}}}  # fmt: skip
    assert countries.read(api) == [Country("location--egypt", ("Egypt", egypt))]


def test_short_words_and_look_alikes_do_not_match():
    assert countries.mentioned("tell us about the leak", [US]) == []
    assert countries.mentioned("Syriana is a film", [SYRIA]) == []
