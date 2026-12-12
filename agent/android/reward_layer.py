"""The 「恭喜获得」 reward layer (refactor stage 3, moved verbatim from dig.py): its nodes and the evidence every page
task checks before it accepts a page or taps (layer_evidence). Reads only; nothing here sends input."""
from __future__ import annotations

from android import actions

# The shared 「恭喜获得」 layer's texts (android_monthly.json): positive evidence that a frame is no mere transition.
LAYER_TITLE, LAYER_HINT = "MaaNikki_Android_RewardLayerTitle", "MaaNikki_Android_RewardLayerHint"


def _any(recognize, nodes) -> bool:
    for node in nodes:
        result = recognize(node)
        if result is None or actions._hit(result):
            return True
    return False


def layer_evidence(recognize) -> bool:
    """The 「恭喜获得」 layer's title or hint read on the frame (a check that could not run counts): over a page that
    still reads, too. No page is accepted and no tap sent on such a frame."""
    return _any(recognize, (LAYER_TITLE, LAYER_HINT))
