"""The help assistant (0.34): keksdose's, which kastlan ported, as one package.

The help corpus an app generates from its own frontend, and the keyword search over it
(:class:`HelpCorpus`, :class:`SearchTuning`, :class:`Topic`); for the app's generator script,
:mod:`eifi1_server_kit.assistant.corpus_build`.
"""

from __future__ import annotations

from eifi1_server_kit.assistant.corpus import CORPUS_VERSION, HelpCorpus, SearchTuning, Topic, fold

__all__ = ["CORPUS_VERSION", "HelpCorpus", "SearchTuning", "Topic", "fold"]
