"""The instrument groups MuScriptor can be told to look for.

The names are exactly those of `muscriptor list-instruments`. Voice is handled by
the dedicated voice transcriber and drums are not shown in the viewer, so
neither is offered as a choice for the instrument layers.
"""

from collections.abc import Iterable

ALL_INSTRUMENTS: tuple[str, ...] = (
    "acoustic_piano", "electric_piano", "chromatic_percussion", "organ",
    "acoustic_guitar", "clean_electric_guitar", "distorted_electric_guitar",
    "acoustic_bass", "electric_bass",
    "violin", "viola", "cello", "contrabass", "orchestral_harp", "timpani",
    "string_ensemble", "synth_strings",
    "voice", "orchestra_hit",
    "trumpet", "trombone", "tuba", "french_horn", "brass_section",
    "soprano_and_alto_sax", "tenor_sax", "baritone_sax",
    "oboe", "english_horn", "bassoon", "clarinet", "flutes",
    "synth_lead", "synth_pad", "drums",
)

_NOT_FOR_MUSIC_LAYERS = frozenset({"voice", "drums"})

# What is searched for when the user ticks nothing: every musical instrument.
MUSIC_INSTRUMENTS: tuple[str, ...] = tuple(i for i in ALL_INSTRUMENTS if i not in _NOT_FOR_MUSIC_LAYERS)

# These go to the viewer's "bass" layer; everything else goes to "other".
BASS_INSTRUMENTS = frozenset({"acoustic_bass", "electric_bass", "contrabass"})


def parse_instruments(value: str | Iterable[str] | None) -> list[str]:
    """Valid instrument names from a comma-separated string or a list, in order,
    without duplicates. Unknown names are dropped, and an empty result means
    "let the model decide"."""
    if value is None:
        return []
    names = value.split(",") if isinstance(value, str) else value
    wanted = {name.strip() for name in names}
    return [i for i in MUSIC_INSTRUMENTS if i in wanted]


def format_instruments(names: Iterable[str]) -> str | None:
    """Comma-separated form for storage and command lines; None when empty."""
    joined = ",".join(names)
    return joined or None
