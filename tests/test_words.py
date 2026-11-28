from conftest import make_alignment

from storyrig.alignment import Word, words_from_alignment
from storyrig.providers.base import CharacterAlignment


def texts(text):
    return [w.text for w in words_from_alignment(make_alignment(text))]


def test_words_take_the_time_of_their_first_and_last_characters():
    words = words_from_alignment(make_alignment("Hello there."))
    assert words == [Word("Hello", 0, 250), Word("there.", 300, 600)]


def test_punctuation_and_numbers_stay_attached():
    assert texts('In 2024, 3.5 million people said "wow!" (twice).') == [
        "In",
        "2024,",
        "3.5",
        "million",
        "people",
        "said",
        '"wow!"',
        "(twice).",
    ]
    assert texts("$1,200 at 9:30 a.m. — up 12%") == [
        "$1,200",
        "at",
        "9:30",
        "a.m.",
        "—",
        "up",
        "12%",
    ]


def test_unicode_text():
    assert texts("Café déjà vu, señor. 東京 🎉 naïve") == [
        "Café",
        "déjà",
        "vu,",
        "señor.",
        "東京",
        "🎉",
        "naïve",
    ]


def test_runs_of_whitespace_and_edges_produce_no_empty_words():
    assert texts("  one \n\n two\tthree  ") == ["one", "two", "three"]
    assert texts("   ") == []


def test_words_are_monotonic_even_if_character_times_overlap():
    alignment = CharacterAlignment(
        characters=tuple("ab cd"),
        start_s=(0.0, 0.1, 0.2, 0.25, 0.3),
        end_s=(0.1, 0.4, 0.4, 0.3, 0.35),  # "ab" ends after "cd" starts
    )
    first, second = words_from_alignment(alignment)
    assert (first.start_ms, first.end_ms) == (0, 400)
    assert second.start_ms == 400 and second.end_ms >= second.start_ms
